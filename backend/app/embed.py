"""Build/rebuild local Pokémon embeddings; no LLM API key required.

uv run python -m app.embed           # only missing/changed documents
uv run python -m app.embed --force   # re-embed every document
"""

import argparse

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import reference_engine
from app.semantic import embedding
from app.semantic.index import rebuild


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="re-embed every Pokémon")
    args = parser.parse_args()
    try:
        embedding.prepare_model()
        engine = reference_engine(get_settings().reference_db, writable=True)
        with Session(engine) as session:
            report = rebuild(session, force=args.force)
            session.commit()
    except embedding.SemanticUnavailable as exc:
        parser.exit(1, f"{exc}\n")
    print(
        f"Semantic index: {report.total} Pokémon, {report.updated} updated, {report.unchanged} unchanged"
    )


if __name__ == "__main__":
    main()
