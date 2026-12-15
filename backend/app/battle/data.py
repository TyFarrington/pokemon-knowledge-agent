"""Everything a battle needs, loaded from the database into plain, immutable values."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Move, Pokemon, PokemonMove, PokemonType, Stats, Type, TypeEfficacy
from app.retrieval.derived import StatLine
from app.retrieval.structured import normalize_name


@dataclass(frozen=True)
class MoveInfo:
    name: str
    type_id: int | None  # None: typeless (Struggle, confusion self-hit)
    type_name: str
    damage_class: str  # physical | special | status
    power: int | None
    accuracy: int | None  # None: never misses
    pp: int
    priority: int = 0
    target: str | None = None
    category: str | None = None  # PokéAPI meta category: damage, damage-ailment, ohko, ...
    ailment: str | None = None
    ailment_chance: int = 0  # % (0 with category "ailment" means always)
    flinch_chance: int = 0
    crit_rate: int = 0
    drain: int = 0  # % of damage dealt healed (< 0: recoil)
    healing: int = 0  # % of max HP healed
    min_hits: int | None = None
    max_hits: int | None = None
    min_turns: int | None = None
    max_turns: int | None = None
    stat_chance: int = 0
    stat_changes: tuple[tuple[str, int], ...] = ()
    short_effect: str | None = None


@dataclass(frozen=True)
class Species:
    id: int
    name: str
    type_ids: tuple[int, ...]
    type_names: tuple[str, ...]
    base: StatLine
    learnset: tuple[MoveInfo, ...]  # every move it learns (R/B/Y, or its first games), once each


@dataclass(frozen=True)
class World:
    efficacy: dict[tuple[int, int], float]  # (attacking, defending) -> multiplier, non-1x only
    type_names: dict[int, str]
    type_ids: dict[str, int]

    def multiplier(self, move_type: int | None, defenders: tuple[int, ...]) -> float:
        if move_type is None:
            return 1.0
        result = 1.0
        for d in defenders:
            result *= self.efficacy.get((move_type, d), 1.0)
        return result


def load_world(session: Session) -> World:
    names = {tid: name for tid, name in session.execute(select(Type.id, Type.name))}
    efficacy = {
        (a, d): float(m)
        for a, d, m in session.execute(
            select(
                TypeEfficacy.attacking_type_id,
                TypeEfficacy.defending_type_id,
                TypeEfficacy.multiplier,
            )
        )
    }
    return World(efficacy=efficacy, type_names=names, type_ids={n: i for i, n in names.items()})


def resolve(session: Session, name_or_id: str | int) -> Pokemon | None:
    if isinstance(name_or_id, int) or str(name_or_id).strip().isdigit():
        return session.get(Pokemon, int(name_or_id))
    return session.scalar(select(Pokemon).where(Pokemon.name == normalize_name(str(name_or_id))))


def load_species(session: Session, pokemon: Pokemon, world: World) -> Species:
    type_ids = tuple(
        session.scalars(
            select(PokemonType.type_id)
            .where(PokemonType.pokemon_id == pokemon.id)
            .order_by(PokemonType.slot)
        )
    )
    stats = session.get(Stats, pokemon.id)
    assert stats is not None
    moves = session.scalars(
        select(Move)
        .join(PokemonMove, PokemonMove.move_id == Move.id)
        .where(PokemonMove.pokemon_id == pokemon.id)
        .distinct()
        .order_by(Move.name)
    ).all()
    return Species(
        id=pokemon.id,
        name=pokemon.name,
        type_ids=type_ids,
        type_names=tuple(world.type_names[t] for t in type_ids),
        base=StatLine(
            stats.hp,
            stats.attack,
            stats.defense,
            stats.special_attack,
            stats.special_defense,
            stats.speed,
        ),
        learnset=tuple(move_info(m, world) for m in moves),
    )


def move_info(m: Move, world: World) -> MoveInfo:
    return MoveInfo(
        name=m.name,
        type_id=m.type_id,
        type_name=world.type_names.get(m.type_id, "normal"),
        damage_class=m.damage_class,
        power=m.power,
        accuracy=m.accuracy,
        pp=m.pp or 10,
        priority=m.priority or 0,
        target=m.target,
        category=m.effect_category,
        ailment=m.ailment,
        ailment_chance=m.ailment_chance or 0,
        flinch_chance=m.flinch_chance or 0,
        crit_rate=m.crit_rate or 0,
        drain=m.drain or 0,
        healing=m.healing or 0,
        min_hits=m.min_hits,
        max_hits=m.max_hits,
        min_turns=m.min_turns,
        max_turns=m.max_turns,
        stat_chance=m.stat_chance or 0,
        stat_changes=tuple((c["stat"], c["change"]) for c in (m.stat_changes or [])),
        short_effect=m.short_effect,
    )
