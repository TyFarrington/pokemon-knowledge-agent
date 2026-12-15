import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import OperationalError

from app.models import UserBase
from app.user_data import BACKUPS_KEPT, alembic_config, backup, migrate, sqlite_url

USER_TABLES = {"conversations", "messages", "tool_calls", "app_settings"}


def tables(path: Path) -> set[str]:
    engine = create_engine(sqlite_url(path))
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_migrations_build_user_data_and_roll_back(tmp_path: Path) -> None:
    db = tmp_path / "user.db"
    assert migrate(db) is None  # a first run has nothing to back up
    assert USER_TABLES <= tables(db)
    # The Pokémon tables never live in user.db: they're in reference.db.
    assert not {"pokemon", "pokemon_embeddings"} & tables(db)

    command.downgrade(alembic_config(db), "base")
    assert not USER_TABLES & tables(db)
    command.upgrade(alembic_config(db), "head")
    assert USER_TABLES <= tables(db)


def test_migrations_match_the_models(tmp_path: Path) -> None:
    db = tmp_path / "user.db"
    migrate(db)
    engine = create_engine(sqlite_url(db))
    try:
        with engine.connect() as conn:
            assert compare_metadata(MigrationContext.configure(conn), UserBase.metadata) == []
    finally:
        engine.dispose()


def test_migrating_existing_data_keeps_a_copy_first(tmp_path: Path) -> None:
    db = tmp_path / "user.db"
    with closing(sqlite3.connect(db)) as conn:  # data from before migrations existed
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute("INSERT INTO notes VALUES ('keep me')")
        conn.commit()

    saved = migrate(db)

    assert saved is not None and saved.parent == tmp_path / "backups"
    with closing(sqlite3.connect(saved)) as conn:
        assert conn.execute("SELECT body FROM notes").fetchall() == [("keep me",)]
    assert USER_TABLES <= tables(db)
    assert migrate(db) is None  # already current: no second copy


def test_backups_are_pruned_to_the_newest(tmp_path: Path) -> None:
    db = tmp_path / "user.db"
    migrate(db)
    made = [backup(db) for _ in range(BACKUPS_KEPT + 2)]
    kept = sorted((tmp_path / "backups").glob("user-*.db"))
    assert kept == made[-BACKUPS_KEPT:]


def test_the_app_cannot_change_pokemon_facts(migrated_engine: Engine) -> None:
    """reference.db is attached read-only outside tests (tests attach it writable to seed)."""
    from app.config import get_settings
    from app.db import app_engine

    settings = get_settings()
    engine = app_engine(settings.user_db, settings.reference_db)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM pokemon")).scalar_one() == 0
            with pytest.raises(OperationalError, match="readonly"):
                conn.execute(text("INSERT INTO types (id, name) VALUES (999, 'hacked')"))
            # this person's own data stays writable
            conn.execute(text("INSERT INTO app_settings (key, value, updated_at) VALUES "
                              "('probe', '1', '2026-01-01 00:00:00')"))  # fmt: skip
            conn.rollback()
    finally:
        engine.dispose()
