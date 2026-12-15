"""SQLite access: two files per install, no database server.

The app opens user.db (this person's chats and settings) and attaches reference.db (the Pokémon
facts) read-only as `ref`. SQLite looks unqualified table names up in both, so queries read
`pokemon` or write `conversations` without naming a file, and nothing the app does at runtime can
change a Pokémon fact. Ingestion and embedding build reference.db through `reference_engine`.
"""

import sqlite3
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.config import get_settings


class DataMissing(RuntimeError):
    """reference.db hasn't been built (or shipped) yet."""


def _uri(path: Path, mode: str) -> str:
    return f"{path.resolve().as_uri()}?mode={mode}"


def _engine(path: Path, mode: str, reference: Path | None, reference_mode: str) -> Engine:
    if reference is not None and not reference.exists():
        raise DataMissing(f"Pokémon data not found at {reference}. Run `python -m app.ingest`.")

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(_uri(path, mode), uri=True, check_same_thread=False)
        # The driver's own transaction handling breaks savepoints; SQLAlchemy issues BEGIN itself
        # (see _begin below), the recipe from SQLAlchemy's SQLite dialect docs.
        conn.isolation_level = None
        conn.execute("PRAGMA foreign_keys = ON")  # off by default in SQLite: needed for CASCADE
        conn.execute("PRAGMA busy_timeout = 5000")
        if reference is not None:
            conn.execute("ATTACH DATABASE ? AS ref", (_uri(reference, reference_mode),))
        return conn

    engine = create_engine("sqlite://", creator=connect, poolclass=QueuePool)

    @event.listens_for(engine, "begin")
    def _begin(conn: Connection) -> None:
        conn.exec_driver_sql("BEGIN")
        # Lets callers tell whether this transaction has written anything (has_own_writes).
        conn.info["changes_at_begin"] = conn.connection.dbapi_connection.total_changes

    return engine


def app_engine(user_db: Path, reference_db: Path, *, reference_writable: bool = False) -> Engine:
    """user.db with reference.db attached; tests attach a writable reference to seed it."""
    user_db.parent.mkdir(parents=True, exist_ok=True)
    return _engine(user_db, "rwc", reference_db, "rw" if reference_writable else "ro")


def reference_engine(reference_db: Path, *, writable: bool = False) -> Engine:
    """reference.db on its own, for building it (ingestion, embedding) or reading it in tools."""
    if writable:
        reference_db.parent.mkdir(parents=True, exist_ok=True)
    return _engine(reference_db, "rwc" if writable else "ro", None, "ro")


def has_own_writes(session: Session) -> bool:
    """Whether the session's current transaction has written rows it hasn't committed yet."""
    conn = session.connection()
    changes = conn.connection.dbapi_connection.total_changes
    return changes > conn.info.get("changes_at_begin", changes)


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return app_engine(settings.user_db, settings.reference_db)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    with _session_factory()() as session:
        yield session
