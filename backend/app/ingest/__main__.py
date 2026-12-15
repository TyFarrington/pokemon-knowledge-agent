"""Build reference.db: Pokédex #1..N plus their complete evolution families, from PokéAPI.

    uv run python -m app.ingest                  # Gen 1 (#1-151) + families (Pichu, Crobat…)
    uv run python -m app.ingest --limit 100
    uv run python -m app.ingest --no-families    # strictly #1..N

Re-runnable: a fresh file is built next to reference.db, given its semantic index, and only then
swapped in, so a failed run leaves the previous data intact. Chats live in user.db and are never
touched. Responses are cached under backend/.cache/pokeapi.
"""

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import Engine, insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import reference_engine
from app.ingest import models3d, transform
from app.ingest.pokeapi import PokeApiClient
from app.models import (
    Ability,
    EggGroup,
    Evolution,
    Move,
    Pokemon,
    PokemonAbility,
    PokemonEggGroup,
    PokemonMove,
    PokemonType,
    ReferenceBase,
    Stats,
    Type,
    TypeEfficacy,
)
from app.semantic import embedding
from app.semantic import index as semantic_index

DEFAULT_LIMIT = 151  # all of Gen 1
# The 18 battle types (PokéAPI ids 10001+ are 'unknown'/'shadow').
TYPE_IDS = range(1, 19)


def roster(client: PokeApiClient, limit: int, include_families: bool = True) -> list[int]:
    """Dex ids to ingest: #1..limit, plus every species in their evolution chains, so families
    are never cut off at the boundary (Pichu -> Pikachu, Golbat -> Crobat, Voltorb -> Electrode).

    Relies on default-form Pokémon ids matching species ids, which holds for all of these.
    """
    ids = set(range(1, limit + 1))
    if include_families:
        for dex_id in range(1, limit + 1):
            chain = client.get("pokemon-species", dex_id).get("evolution_chain")
            if chain:
                chain_data = client.get("evolution-chain", transform.id_from_url(chain["url"]))
                ids |= transform.chain_species_ids(chain_data)
    return sorted(ids)


def collect(client: PokeApiClient, dex_ids: list[int]) -> dict[str, list[dict]]:
    pokemon, pokemon_types, pokemon_abilities, stats = [], [], [], []
    egg_groups: dict[int, dict] = {}
    pokemon_egg_groups, pokemon_moves = [], []
    chain_ids: set[int] = set()

    types, efficacy = [], []
    for type_id in TYPE_IDS:
        raw_type = client.get("type", type_id)
        types.append({"id": raw_type["id"], "name": raw_type["name"]})
        efficacy.extend(transform.efficacy_rows(raw_type))

    models = models3d.load_index()
    wanted = [u for i in dex_ids for f, u in models.get(i, {}).items() if f in ("regular", "shiny")]
    available = models3d.check_available(wanted)
    # Body shapes pick each model's idle style (arms, wings, fins); species responses are cached.
    shapes = {i: (client.get("pokemon-species", i).get("shape") or {}).get("name") for i in dex_ids}
    posed = models3d.build_posed(models, dex_ids, available, shapes)
    for i, dex_id in enumerate(dex_ids, start=1):
        raw = client.get("pokemon", dex_id)
        species = client.get("pokemon-species", dex_id)
        row = transform.pokemon_row(raw, species) | transform.model_columns(
            models3d.forms_for(models, dex_id, available)
        )
        if dex_id in posed:  # generated model, posed snake, or a baked idle (models3d)
            row["model_3d_url"] = posed[dex_id]["regular"]
            if "shiny" in posed[dex_id]:
                row["model_3d_shiny_url"] = posed[dex_id]["shiny"]
        pokemon.append(row)
        if row["evolution_chain_id"]:
            chain_ids.add(row["evolution_chain_id"])

        for t in transform.type_rows(raw):
            t.pop("type_name")
            pokemon_types.append(t)
        pokemon_abilities.extend(transform.ability_rows(raw))
        for group in transform.egg_group_rows(species):
            egg_groups[group["id"]] = group
            pokemon_egg_groups.append({"pokemon_id": dex_id, "egg_group_id": group["id"]})
        # Red/Blue/Yellow; later family members: Gen 1 moves from their first games.
        learnset, row["learnset_source"] = transform.gen1_learnset(raw)
        pokemon_moves.extend(learnset)
        stats.append(transform.stats_row(raw))
        print(f"\rfetched {i}/{len(dex_ids)}", end="", file=sys.stderr)
    print(file=sys.stderr)

    ability_ids = sorted({a["ability_id"] for a in pokemon_abilities})
    abilities = [transform.ability_row(client.get("ability", i)) for i in ability_ids]

    move_ids = sorted({m["move_id"] for m in pokemon_moves})
    moves = [transform.move_row(client.get("move", i)) for i in move_ids]

    known = {p["id"] for p in pokemon}
    evolutions = [
        edge
        for chain_id in sorted(chain_ids)
        for edge in transform.evolution_edges(client.get("evolution-chain", chain_id), known)
    ]

    return {
        "types": types,
        "type_efficacy": efficacy,
        "abilities": abilities,
        "egg_groups": sorted(egg_groups.values(), key=lambda r: r["id"]),
        "moves": moves,
        "pokemon": pokemon,
        "pokemon_types": pokemon_types,
        "pokemon_abilities": pokemon_abilities,
        "pokemon_egg_groups": pokemon_egg_groups,
        "pokemon_moves": pokemon_moves,
        "stats": stats,
        "evolutions": evolutions,
    }


def load(engine: Engine, rows: dict[str, list[dict]]) -> None:
    """Create the reference schema in an empty file and fill it, parents before children."""
    ReferenceBase.metadata.create_all(engine)
    order = [
        (Type, "types"),
        (TypeEfficacy, "type_efficacy"),
        (Ability, "abilities"),
        (EggGroup, "egg_groups"),
        (Move, "moves"),
        (Pokemon, "pokemon"),
        (PokemonType, "pokemon_types"),
        (PokemonAbility, "pokemon_abilities"),
        (PokemonEggGroup, "pokemon_egg_groups"),
        (PokemonMove, "pokemon_moves"),
        (Stats, "stats"),
        (Evolution, "evolutions"),
    ]
    with engine.begin() as conn:
        for model, key in order:
            if rows[key]:
                conn.execute(insert(model), rows[key])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument(
        "--no-families",
        action="store_true",
        help="don't add evolution-family members outside #1..limit",
    )
    args = parser.parse_args()

    with PokeApiClient() as client:
        dex_ids = roster(client, args.limit, include_families=not args.no_families)
        rows = collect(client, dex_ids)
    build(rows, get_settings().reference_db)


def build(rows: dict[str, list[dict]], target: Path) -> None:
    building = target.with_name(f"{target.stem}.building{target.suffix}")
    building.unlink(missing_ok=True)
    engine = reference_engine(building, writable=True)
    try:
        load(engine, rows)
        summary = ", ".join(f"{k}={len(v)}" for k, v in rows.items())
        print(f"ingested: {summary}")
        rebuild_semantic_index(engine)
    finally:
        engine.dispose()
    # Fails while a running app has the old file open on Windows: stop the backend first.
    os.replace(building, target)
    print(f"reference data: {target}")


def rebuild_semantic_index(engine: Engine) -> None:
    """A new reference.db has no embeddings yet; build them here (local CPU, no API key or cost)
    so semantic search works straight away. Without the model it stays off until `app.embed`."""
    try:
        embedding.prepare_model()
        with Session(engine) as session:
            report = semantic_index.rebuild(session)
            session.commit()
    except embedding.SemanticUnavailable as exc:
        print(f"semantic index NOT rebuilt, semantic_search is off: {exc}", file=sys.stderr)
        return
    print(f"semantic index: {report.total} Pokémon, {report.updated} embedded")


if __name__ == "__main__":
    main()
