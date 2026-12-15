"""A disposable discovery index; relational Pokémon records still own the facts."""

from datetime import datetime

from sqlalchemy import DDL, ForeignKey, Integer, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import ReferenceBase as Base
from app.models.column_types import Embedding, UtcDateTime, utcnow


class PokemonEmbedding(Base):
    __tablename__ = "pokemon_embeddings"

    pokemon_id: Mapped[int] = mapped_column(
        ForeignKey("pokemon.id", ondelete="CASCADE"), primary_key=True
    )
    document: Mapped[str] = mapped_column(Text)
    document_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(160))
    embedding: Mapped[list[float]] = mapped_column(Embedding(384))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


# Keyword half of hybrid search (app/retrieval/semantic.py): SQLite full-text search over the same
# documents, rowid = pokemon_id, refreshed by app/semantic/index.py whenever the index is rebuilt.
# Porter stemming matches word forms ("attacks"/"attacker"), as the old Postgres search did.
# Two columns, weighted at query time: `identity` (name, species, type: what the Pokémon is) and
# `details` (the rest, e.g. "weak to psychic"), so "psychic" finds Psychic types before the
# dozens of Pokémon merely weak to Psychic.
FTS_TABLE = "pokemon_documents_fts"
FTS_DDL = (
    f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5(identity, details, tokenize='porter unicode61')"
)
event.listen(PokemonEmbedding.__table__, "after_create", DDL(FTS_DDL))
event.listen(PokemonEmbedding.__table__, "before_drop", DDL(f"DROP TABLE IF EXISTS {FTS_TABLE}"))
