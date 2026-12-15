"""user.db: created on first run and migrated on upgrade, with a copy kept first.

    uv run python -m app.user_data      # what the backend also does at startup

Only user.db has migrations: reference.db is rebuilt from scratch, never upgraded in place.
"""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.config import get_settings

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
BACKUPS_KEPT = 5


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.resolve().as_posix()}"


def alembic_config(user_db: Path) -> Config:
    # No .ini file: alembic.ini's logging setup would reconfigure the running server's loggers.
    cfg = Config()
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(user_db).replace("%", "%%"))  # configparser
    return cfg


def current_revision(user_db: Path) -> str | None:
    if not user_db.exists():
        return None
    with closing(sqlite3.connect(user_db)) as conn:
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:  # a file with no migrations applied yet
            return None
    return row[0] if row else None


def backup(user_db: Path) -> Path:
    """A consistent copy (SQLite's online backup, safe with WAL) in backups/, newest kept."""
    folder = user_db.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = folder / f"{user_db.stem}-{current_revision(user_db) or 'new'}-{stamp}.db"
    with closing(sqlite3.connect(user_db)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    for old in sorted(folder.glob(f"{user_db.stem}-*.db"))[:-BACKUPS_KEPT]:
        old.unlink()
    return target


def migrate(user_db: Path) -> Path | None:
    """Bring user.db to the latest schema. Returns the backup made first, if one was needed."""
    user_db.parent.mkdir(parents=True, exist_ok=True)
    cfg = alembic_config(user_db)
    head = ScriptDirectory.from_config(cfg).get_current_head()
    current = current_revision(user_db)
    if current == head:
        return None
    saved = backup(user_db) if user_db.exists() and user_db.stat().st_size else None
    command.upgrade(cfg, "head")
    return saved


if __name__ == "__main__":
    path = get_settings().user_db
    saved = migrate(path)
    print(f"user data at {path} is current" + (f" (previous copy: {saved})" if saved else ""))
