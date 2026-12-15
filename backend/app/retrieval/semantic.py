"""Embeddings discover canonical IDs; relational records supply every returned fact.

Hybrid ranking: the embedding ranking (meaning) is fused with SQLite full-text search over the
same documents (exact words), so literal terms like "mouse" or "shell" aren't lost by the small
local model. Both rankings only choose *which* Pokémon to return.
"""

import re
from collections import defaultdict
from collections.abc import Sequence

import numpy as np
from pydantic import BaseModel
from sqlalchemy import ColumnElement, Integer, column, func, literal_column, select, table
from sqlalchemy.orm import Session

from app.models import Pokemon, PokemonEmbedding
from app.models.semantic import FTS_TABLE
from app.retrieval import structured
from app.retrieval.schemas import PokemonDetail
from app.semantic import documents, embedding

CANDIDATES = 40  # per ranking, before fusion
RRF_K = 60  # standard reciprocal-rank-fusion damping constant
# Keywords break ties toward literal matches without overriding meaning. Measured on the semantic
# eval queries + probes: 1:0.5 found every expected Pokémon in 11/12 (vector only 10/12; 1:1 also
# 10/12, because common words like "slow" add noise). Re-measure before changing.
MEANING_WEIGHT, KEYWORD_WEIGHT = 1.0, 0.5
# Within the keyword ranking, a word in what the Pokémon *is* (name, species, type) counts this
# many times a word elsewhere in its document (bm25 column weights; see models/semantic.py).
# Measured on the probe queries: 1.5–3 bring back the Abra line for "psychic spoon bender" with
# the rest unchanged; 4 lets species words take over ("Tiny Bird" Pidgey for "tiny pink fairy").
IDENTITY_WEIGHT = 2.0
# Postgres's english stop words (its search configuration before the move to SQLite), so the same
# filler words are ignored now that SQLite's full-text search does the matching.
_STOP_WORDS_TEXT = """
i me my myself we our ours ourselves you your yours yourself yourselves he him his himself
she her hers herself it its itself they them their theirs themselves what which who whom this
that these those am is are was were be been being have has had having do does did doing a an
the and but if or because as until while of at by for with about against between into through
during before after above below to from up down in out on off over under again further then
once here there when where why how all any both each few more most other some such no nor not
only own same so than too very s t can will just don should now"""
STOP_WORDS = frozenset(_STOP_WORDS_TEXT.split())


class SemanticResults(BaseModel):
    query: str
    pokemon: list[PokemonDetail]


def fuse_rankings(*weighted: tuple[Sequence[int], float]) -> list[int]:
    """Weighted reciprocal rank fusion: items ranked well by several lists rise; ties by id."""
    scores: dict[int, float] = defaultdict(float)
    for ranking, weight in weighted:
        for rank, pid in enumerate(ranking, start=1):
            scores[pid] += weight / (RRF_K + rank)
    return sorted(scores, key=lambda pid: (-scores[pid], pid))


def _by_keywords(
    session: Session, query: str, compatible: tuple[ColumnElement[bool], ...]
) -> list[int]:
    """Documents containing ANY query word (stemmed, stop words dropped), best match first."""
    words = dict.fromkeys(w for w in re.findall(r"\w+", query.lower()) if w not in STOP_WORDS)
    if not words:
        return []
    # Each word quoted, so FTS5 syntax in a question (AND, NEAR, *, column:) is only ever text.
    any_word = " OR ".join(f'"{w}"' for w in words)
    fts = table(FTS_TABLE, column("rowid", Integer))
    match_table = literal_column(FTS_TABLE)
    return list(
        session.scalars(
            select(fts.c.rowid)
            .join(PokemonEmbedding, PokemonEmbedding.pokemon_id == fts.c.rowid)
            .where(*compatible, match_table.op("MATCH")(any_word))
            # bm25: lower is a better match; weights follow the columns (identity, details).
            .order_by(func.bm25(match_table, IDENTITY_WEIGHT, 1.0), fts.c.rowid)
            .limit(CANDIDATES)
        ).all()
    )


def _by_meaning(
    session: Session, vector: list[float], compatible: tuple[ColumnElement[bool], ...]
) -> list[int]:
    """Closest documents by cosine similarity, ties by id. An exact scan over every embedding:
    188 vectors take well under a millisecond, so no vector index or extension is needed."""
    rows = session.execute(
        select(PokemonEmbedding.pokemon_id, PokemonEmbedding.embedding).where(*compatible)
    ).all()
    if not rows:
        return []
    ids = [pid for pid, _ in rows]
    matrix = np.array([emb for _, emb in rows], dtype=np.float64)
    query = np.asarray(vector, dtype=np.float64)
    similarity = matrix @ query / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(query))
    order = sorted(range(len(ids)), key=lambda i: (-similarity[i], ids[i]))
    return [ids[i] for i in order[:CANDIDATES]]


def search(session: Session, query: str, limit: int = 5) -> SemanticResults:
    query = query.strip()
    if not query or len(query) > 1000:
        raise ValueError("Semantic query must contain 1–1000 non-whitespace characters.")
    if not 1 <= limit <= 20:
        raise ValueError("Semantic result limit must be between 1 and 20.")
    compatible = (
        PokemonEmbedding.model == embedding.MODEL_ID,
        PokemonEmbedding.document_version == documents.DOCUMENT_VERSION,
    )
    total = session.scalar(select(func.count()).select_from(Pokemon)) or 0
    indexed = (
        session.scalar(select(func.count()).select_from(PokemonEmbedding).where(*compatible)) or 0
    )
    if not total or indexed != total:
        raise embedding.SemanticUnavailable(
            f"Semantic index is missing, incomplete, or uses an older model/template. {embedding.REBUILD_COMMAND}"
        )
    vector = embedding.embed_query(query)
    by_meaning = _by_meaning(session, vector, compatible)
    by_keywords = _by_keywords(session, query, compatible)
    ids = fuse_rankings((by_meaning, MEANING_WEIGHT), (by_keywords, KEYWORD_WEIGHT))[:limit]
    # No stored prose, distances or scores enter answers; hydrate candidates from today's facts.
    found = [structured.get_pokemon(session, pid) for pid in ids]
    return SemanticResults(query=query, pokemon=[p for p in found if p is not None])
