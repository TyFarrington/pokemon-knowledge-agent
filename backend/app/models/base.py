from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Deterministic constraint names so Alembic autogenerate/downgrades are stable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class ReferenceBase(DeclarativeBase):
    """Tables in reference.db: the Pokémon facts and their semantic index. Built from scratch by
    `python -m app.ingest` and read-only to the running app, so the schema is these models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UserBase(DeclarativeBase):
    """Tables in user.db: this person's chats and settings. Kept across app updates, so every
    schema change is an Alembic migration."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
