import sqlite3

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError


class DataHealth(BaseModel):
    reference_ready: bool  # reference.db is there and holds Pokémon
    pokemon: int = 0
    semantic_index: int = 0  # Pokémon with an embedding: semantic search needs all of them
    user_data_ready: bool = False  # user.db is migrated (chats and settings can be saved)
    sqlite_version: str = sqlite3.sqlite_version
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.reference_ready and self.user_data_ready


def check_data(engine: Engine) -> DataHealth:
    """Can the app read the Pokémon data and save this person's own?

    Useful queries:
      SELECT count(*) FROM pokemon                     -- reference.db (attached as `ref`)
      SELECT version_num FROM alembic_version          -- user.db
    """
    try:
        with engine.connect() as conn:
            pokemon = conn.execute(text("SELECT count(*) FROM pokemon")).scalar_one()
            indexed = conn.execute(text("SELECT count(*) FROM pokemon_embeddings")).scalar_one()
            migrated = conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one()
    except SQLAlchemyError as exc:
        # A missing table or unreadable file: report it instead of raising a 500.
        return DataHealth(reference_ready=False, error=type(exc.orig or exc).__name__)
    return DataHealth(
        reference_ready=pokemon > 0,
        pokemon=pokemon,
        semantic_index=indexed,
        user_data_ready=migrated == 1,
    )
