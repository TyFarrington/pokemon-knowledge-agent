"""Deterministic, incremental rebuilding of the disposable semantic index: an embedding
per Pokémon document, plus the full-text table hybrid search reads its keywords from."""

import hashlib
from collections.abc import Callable

from pydantic import BaseModel
from sqlalchemy import column, insert, select, table, text
from sqlalchemy.dialects.sqlite import insert as upsert
from sqlalchemy.orm import Session

from app.models import PokemonEmbedding
from app.models.column_types import utcnow
from app.models.semantic import FTS_DDL, FTS_TABLE
from app.semantic import documents, embedding


def content_hash(document: str) -> str:
    return hashlib.sha256(document.encode("utf-8")).hexdigest()


class RebuildReport(BaseModel):
    total: int
    updated: int
    unchanged: int


def rebuild(
    session: Session,
    *,
    force: bool = False,
    embed: Callable[[list[str]], list[list[float]]] | None = None,
) -> RebuildReport:
    """Caller owns commit. An embedding failure performs no index writes."""
    canonical = documents.build_all(session)
    existing = {row.pokemon_id: row for row in session.scalars(select(PokemonEmbedding))}
    pending = []
    for pid, document in canonical:
        old = existing.get(pid)
        digest = content_hash(document)
        if (
            not force
            and old is not None
            and old.content_hash == digest
            and old.document_version == documents.DOCUMENT_VERSION
            and old.model == embedding.MODEL_ID
        ):
            continue
        pending.append(
            {
                "pokemon_id": pid,
                "document": document,
                "content_hash": digest,
                "document_version": documents.DOCUMENT_VERSION,
                "model": embedding.MODEL_ID,
            }
        )
    if pending:
        embed = embed or embedding.embed_documents
        vectors = embed([row["document"] for row in pending])
        if len(vectors) != len(pending):
            raise embedding.SemanticUnavailable("Embedding model returned the wrong vector count.")
        for row, vector in zip(pending, vectors, strict=True):
            row["embedding"] = embedding.validate_vector(vector)
        statement = upsert(PokemonEmbedding).values(pending)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[PokemonEmbedding.pokemon_id],
                set_={
                    **{
                        name: getattr(statement.excluded, name)
                        for name in (
                            "document",
                            "content_hash",
                            "document_version",
                            "model",
                            "embedding",
                        )
                    },
                    "updated_at": utcnow(),
                },
            )
        )
        session.expire_all()
    _refresh_keywords(session)
    return RebuildReport(
        total=len(canonical), updated=len(pending), unchanged=len(canonical) - len(pending)
    )


def _refresh_keywords(session: Session) -> None:
    """Mirror every stored document into the full-text table (rowid = pokemon_id). Recreated
    whole, so an older reference.db also picks up a changed column layout: 188 short documents
    take milliseconds, and it can never drift from the embeddings."""
    session.execute(text(f"DROP TABLE IF EXISTS {FTS_TABLE}"))
    session.execute(text(FTS_DDL))
    rows = session.execute(select(PokemonEmbedding.pokemon_id, PokemonEmbedding.document)).all()
    if not rows:
        return
    fts = table(FTS_TABLE, column("rowid"), column("identity"), column("details"))
    session.execute(
        insert(fts),
        [
            dict(zip(("identity", "details"), documents.split_identity(doc)), rowid=pid)
            for pid, doc in rows
        ],
    )
