import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

# Every test run gets its own pair of SQLite files, never the dev data in backend/.data. Set before
# anything reads the settings (the app's startup migrates whatever USER_DB points at).
TEST_DATA = Path(tempfile.mkdtemp(prefix="pka-tests-"))
os.environ["REFERENCE_DB"] = str(TEST_DATA / "reference.db")
os.environ["USER_DB"] = str(TEST_DATA / "user.db")

from app.config import get_settings
from app.db import app_engine, reference_engine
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
from app.user_data import migrate


@pytest.fixture(scope="session")
def migrated_engine() -> Iterator[Engine]:
    """An empty reference.db with the current schema and a migrated user.db, attached the way the
    app does it except that tests may write reference data (each inside a rolled-back session)."""
    settings = get_settings()
    builder = reference_engine(settings.reference_db, writable=True)
    ReferenceBase.metadata.create_all(builder)
    builder.dispose()
    migrate(settings.user_db)
    engine = app_engine(settings.user_db, settings.reference_db, reference_writable=True)
    yield engine
    engine.dispose()
    shutil.rmtree(TEST_DATA, ignore_errors=True)


@pytest.fixture
def session(migrated_engine: Engine) -> Iterator[Session]:
    """Seeded session inside a transaction that is always rolled back."""
    with migrated_engine.connect() as conn:
        outer = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            _seed(s)
            yield s
        outer.rollback()


def _stats(pid: int, hp: int, atk: int, df: int, spa: int, spd: int, spe: int) -> Stats:
    return Stats(
        pokemon_id=pid,
        hp=hp,
        attack=atk,
        defense=df,
        special_attack=spa,
        special_defense=spd,
        speed=spe,
    )


GRASS, POISON, ELECTRIC, GROUND = 12, 4, 13, 5

# Real type-chart entries among the four seeded types (attacking, defending, multiplier).
TYPE_CHART = [
    (GRASS, POISON, 0.5),
    (GRASS, GRASS, 0.5),
    (GRASS, GROUND, 2.0),
    (POISON, GRASS, 2.0),
    (POISON, POISON, 0.5),
    (POISON, GROUND, 0.5),
    (ELECTRIC, GRASS, 0.5),
    (ELECTRIC, ELECTRIC, 0.5),
    (ELECTRIC, GROUND, 0.0),
    (GROUND, ELECTRIC, 2.0),
    (GROUND, POISON, 2.0),
    (GROUND, GRASS, 0.5),
]


def _seed(s: Session) -> None:
    """Bulbasaur line, Pikachu/Raichu, Diglett: three chains, dual typing, an item evolution,
    a type immunity (Ground vs Electric), traits, egg groups, and moves."""
    s.add_all(
        [
            Type(id=GRASS, name="grass"),
            Type(id=POISON, name="poison"),
            Type(id=ELECTRIC, name="electric"),
            Type(id=GROUND, name="ground"),
        ]
    )
    # Move.type_id is a plain FK (no relationship), so types must be flushed first.
    s.flush()
    s.add_all(
        [
            Ability(id=65, name="overgrow", short_effect="Powers up Grass moves in a pinch."),
            Ability(id=9, name="static", short_effect="Contact may paralyze the attacker."),
            Ability(id=8, name="sand-veil", short_effect="Raises evasion in a sandstorm."),
            EggGroup(id=1, name="monster"),
            EggGroup(id=7, name="plant"),
            EggGroup(id=5, name="ground"),
            EggGroup(id=6, name="fairy"),
            Move(id=22, name="vine-whip", type_id=GRASS, damage_class="physical", power=45),
            Move(id=85, name="thunderbolt", type_id=ELECTRIC, damage_class="special", power=90),
            Move(id=91, name="dig", type_id=GROUND, damage_class="physical", power=80),
        ]
    )
    s.flush()
    s.add_all(
        TypeEfficacy(attacking_type_id=a, defending_type_id=d, multiplier=m)
        for a, d, m in TYPE_CHART
    )

    # (id, name, chain, (hp, atk, def, spa, spd, spe), color, habitat, shape)
    rows = [
        (1, "bulbasaur", 1, (45, 49, 49, 65, 65, 45), "green", "grassland", "quadruped"),
        (2, "ivysaur", 1, (60, 62, 63, 80, 80, 60), "green", "grassland", "quadruped"),
        (3, "venusaur", 1, (80, 82, 83, 100, 100, 80), "green", "grassland", "quadruped"),
        (25, "pikachu", 10, (35, 55, 40, 50, 50, 90), "yellow", "forest", "upright"),
        (26, "raichu", 10, (60, 90, 55, 90, 80, 110), "yellow", "forest", "upright"),
        (50, "diglett", 28, (10, 55, 25, 35, 45, 95), "brown", "cave", "blob"),
    ]
    for pid, name, chain, _, color, habitat, shape in rows:
        s.add(
            Pokemon(
                id=pid,
                name=name,
                height_dm=7,
                weight_hg=69,
                evolution_chain_id=chain,
                source_url=f"https://pokeapi.co/api/v2/pokemon/{pid}/",
                color=color,
                habitat=habitat,
                shape=shape,
            )
        )
    s.flush()

    for pid in (1, 2, 3):
        s.add_all(
            [
                PokemonType(pokemon_id=pid, slot=1, type_id=GRASS),
                PokemonType(pokemon_id=pid, slot=2, type_id=POISON),
                PokemonAbility(pokemon_id=pid, ability_id=65, slot=1, is_hidden=False),
                PokemonEggGroup(pokemon_id=pid, egg_group_id=1),
                PokemonEggGroup(pokemon_id=pid, egg_group_id=7),
                PokemonMove(pokemon_id=pid, move_id=22, method="level-up", level=7),
            ]
        )
    for pid in (25, 26):
        s.add_all(
            [
                PokemonType(pokemon_id=pid, slot=1, type_id=ELECTRIC),
                PokemonAbility(pokemon_id=pid, ability_id=9, slot=1, is_hidden=False),
                PokemonEggGroup(pokemon_id=pid, egg_group_id=5),
                PokemonEggGroup(pokemon_id=pid, egg_group_id=6),
                PokemonMove(pokemon_id=pid, move_id=85, method="machine", level=None),
            ]
        )
    s.add_all(
        [
            PokemonType(pokemon_id=50, slot=1, type_id=GROUND),
            PokemonAbility(pokemon_id=50, ability_id=8, slot=1, is_hidden=False),
            PokemonEggGroup(pokemon_id=50, egg_group_id=5),
            PokemonMove(pokemon_id=50, move_id=91, method="machine", level=None),
        ]
    )
    s.add_all(_stats(pid, *stats) for pid, _, _, stats, *_ in rows)
    s.add_all(
        [
            Evolution(from_pokemon_id=1, to_pokemon_id=2, trigger="level-up", min_level=16),
            Evolution(from_pokemon_id=2, to_pokemon_id=3, trigger="level-up", min_level=32),
            Evolution(
                from_pokemon_id=25, to_pokemon_id=26, trigger="use-item", item="thunder-stone"
            ),
        ]
    )
    s.flush()


@pytest.fixture(autouse=True)
def _fresh_operational_limits() -> Iterator[None]:
    """The rate limiter and concurrency slots are per process: start every test with them empty."""
    from app.agent import limits

    limits.rate_limiter.reset()
    limits.slots.reset()
    yield
    limits.rate_limiter.reset()
    limits.slots.reset()
