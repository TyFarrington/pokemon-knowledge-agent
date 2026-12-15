"""Structured retrieval: explicit, typed queries over the fixed Pokémon schema.

Every factual answer the agent gives about stats, types, abilities, evolutions, moves, matchups,
or traits should come from one of these functions rather than from the LLM's own memory.
"""

import difflib
import math
from collections.abc import Sequence
from typing import Literal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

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
    Stats,
    Type,
)
from app.retrieval import derived
from app.retrieval.schemas import (
    AbilityDetail,
    AbilityRef,
    CounterRef,
    EvolutionChain,
    EvolutionStep,
    HeadToHead,
    LearnedMove,
    MatchupHit,
    Matchups,
    MoveDetail,
    PokemonDetail,
    PokemonListItem,
    PokemonMedia,
    PokemonSummary,
    SimilarRef,
    StatAggregate,
    StatBlock,
    StatName,
    TypeCount,
    TypeDetail,
)

MAX_LIMIT = 100

_SUMMARY_LOAD = (
    selectinload(Pokemon.types).selectinload(PokemonType.type),
    selectinload(Pokemon.stats),
)


def normalize_name(name: str) -> str:
    """Match PokéAPI slugs: 'Mr. Mime' -> 'mr-mime', ' Nidoran F ' -> 'nidoran-f'."""
    return "-".join(name.strip().lower().replace(".", "").replace("'", "").split())


NameKind = Literal["pokemon", "type", "ability", "move"]
_NAMED = {"pokemon": Pokemon, "type": Type, "ability": Ability, "move": Move}


def suggest_names(session: Session, kind: NameKind, name: str, limit: int = 3) -> list[str]:
    """Closest real names for a misspelling ('pichachu' -> pikachu, pichu). Suggestions only:
    callers never silently swap in a different entity."""
    names = session.scalars(select(_NAMED[kind].name)).all()
    return difflib.get_close_matches(normalize_name(name), names, n=limit, cutoff=0.6)


def _stat_block(stats: Stats) -> StatBlock:
    return StatBlock.model_validate(stats, from_attributes=True)


def _summary(p: Pokemon) -> PokemonSummary:
    return PokemonSummary(
        id=p.id, name=p.name, types=[pt.type.name for pt in p.types], stats=_stat_block(p.stats)
    )


def _summaries(session: Session, stmt: Select[tuple[Pokemon]]) -> list[PokemonSummary]:
    return [_summary(p) for p in session.scalars(stmt.options(*_SUMMARY_LOAD))]


def _steps(session: Session, *where: object) -> list[EvolutionStep]:
    src, dst = Pokemon.__table__.alias("src"), Pokemon.__table__.alias("dst")
    rows = session.execute(
        select(src.c.name, dst.c.name, Evolution.trigger, Evolution.min_level, Evolution.item)
        .join(src, src.c.id == Evolution.from_pokemon_id)
        .join(dst, dst.c.id == Evolution.to_pokemon_id)
        .where(*where)
        .order_by(Evolution.from_pokemon_id, Evolution.to_pokemon_id)
    )
    return [
        EvolutionStep(from_pokemon=f, to_pokemon=t, trigger=trig, min_level=lvl, item=item)
        for f, t, trig, lvl, item in rows
    ]


def _resolve(session: Session, name_or_id: str | int) -> Pokemon | None:
    if isinstance(name_or_id, int) or str(name_or_id).strip().isdigit():
        return session.get(Pokemon, int(name_or_id))
    return session.scalar(select(Pokemon).where(Pokemon.name == normalize_name(str(name_or_id))))


# PokéAPI version groups -> how the games are usually named.
GAME_NAMES = {
    "gold-silver": "Gold/Silver",
    "crystal": "Crystal",
    "ruby-sapphire": "Ruby/Sapphire",
    "diamond-pearl": "Diamond/Pearl",
    "platinum": "Platinum",
    "black-white": "Black/White",
    "x-y": "X/Y",
    "sun-moon": "Sun/Moon",
    "sword-shield": "Sword/Shield",
    "legends-arceus": "Legends: Arceus",
    "scarlet-violet": "Scarlet/Violet",
}


def learnset_note(source: str | None, move_count: int) -> str:
    """Where a Pokémon's moves come from, in one sentence (shown in the Pokédex, the Battle tab
    and to the agent). Later family members aren't in Red/Blue/Yellow."""
    if move_count == 0:
        return "It learns no moves in the games this knowledge base covers."
    if source in (None, "red-blue-yellow"):  # None: ingested before the source was recorded
        return "Every move it learns in Red/Blue/Yellow."
    game = GAME_NAMES.get(source, source.replace("-", " ").title())
    return (
        f"It isn't in Red/Blue/Yellow, so these are the Gen 1 moves it learns in {game}, its "
        "first games. Later moves (like Fairy-type ones) aren't included."
    )


def get_pokemon(session: Session, name_or_id: str | int) -> PokemonDetail | None:
    p = _resolve(session, name_or_id)
    if p is None:
        return None
    abilities = session.execute(
        select(Ability.name, PokemonAbility.is_hidden, Ability.short_effect, Ability.effect)
        .join(PokemonAbility, PokemonAbility.ability_id == Ability.id)
        .where(PokemonAbility.pokemon_id == p.id)
        .order_by(PokemonAbility.slot)
    )
    data = derived.load_battle_data(session)
    egg_groups = session.scalars(
        select(EggGroup.name)
        .join(PokemonEggGroup, PokemonEggGroup.egg_group_id == EggGroup.id)
        .where(PokemonEggGroup.pokemon_id == p.id)
        .order_by(EggGroup.name)
    ).all()
    moves = _learnset(session, p.id)
    return PokemonDetail(
        id=p.id,
        name=p.name,
        genus=p.genus,
        flavor_text=p.flavor_text,
        height_m=p.height_dm / 10,
        weight_kg=p.weight_hg / 10,
        types=[pt.type.name for pt in p.types],
        abilities=[
            AbilityRef(name=n, is_hidden=h, short_effect=se, effect=e) for n, h, se, e in abilities
        ],
        stats=_stat_block(p.stats),
        evolves_from=_steps(session, Evolution.to_pokemon_id == p.id),
        evolves_to=_steps(session, Evolution.from_pokemon_id == p.id),
        artwork_url=p.artwork_url,
        source_url=p.source_url,
        color=p.color,
        shape=p.shape,
        habitat=p.habitat,
        growth_rate=p.growth_rate,
        capture_rate=p.capture_rate,
        is_legendary=p.is_legendary,
        is_mythical=p.is_mythical,
        egg_groups=list(egg_groups),
        archetypes=derived.archetypes(data.stats[p.id]),
        matchups=_matchups(data, p.id),
        counters=_counters(data, p.id, limit=5),
        similar=_similar(data, p.id, limit=3),
        moves=moves,
        learnset_source=p.learnset_source,
        learnset_note=learnset_note(p.learnset_source, len(moves)),
        media=PokemonMedia.model_validate(p),
    )


def list_pokemon(session: Session) -> list[PokemonListItem]:
    """Every Pokémon in Pokédex order, for the Pokédex list and battle pickers."""
    rows = session.scalars(
        select(Pokemon)
        .options(selectinload(Pokemon.types).selectinload(PokemonType.type))
        .options(selectinload(Pokemon.stats))
        .order_by(Pokemon.id)
    ).all()
    return [
        PokemonListItem(
            id=p.id,
            name=p.name,
            types=[pt.type.name for pt in p.types],
            stats=_stat_block(p.stats),
            is_legendary=p.is_legendary,
            is_mythical=p.is_mythical,
            portrait=p.sprite_home or p.artwork_url,
            sprite=p.sprite_front_animated,
        )
        for p in rows
    ]


def _matchups(data: derived.BattleData, pokemon_id: int) -> Matchups:
    profile = derived.defensive_profile(data, pokemon_id)
    return Matchups(
        weak_to={t: m for t, m in profile.items() if m > 1},
        resists={t: m for t, m in profile.items() if 0 < m < 1},
        immune_to=[t for t, m in profile.items() if m == 0],
    )


def _counters(
    data: derived.BattleData, pokemon_id: int, limit: int, include_legendary: bool = False
) -> list[CounterRef]:
    return [
        CounterRef(
            name=data.names[c.pokemon_id],
            types=[data.type_names[t] for t in data.pokemon_types[c.pokemon_id]],
            offense=c.offense.multiplier,
            defense=c.threat.multiplier,
            best_move=c.offense.move,
            threat_move=c.threat.move,
            best_move_type=data.type_names.get(c.offense.type_id) if c.offense.type_id else None,
            threat_move_type=data.type_names.get(c.threat.type_id) if c.threat.type_id else None,
            deals_pct=c.offense.damage_pct,
            takes_pct=c.threat.damage_pct,
        )
        for c in derived.counters(data, pokemon_id, limit, include_legendary)
    ]


def _similar(data: derived.BattleData, pokemon_id: int, limit: int) -> list[SimilarRef]:
    return [
        SimilarRef(
            name=data.names[s.pokemon_id],
            shape=s.shape_label,
            power=s.power_label,
            total_diff=s.total_diff,
        )
        for s in derived.similar_stats(data, pokemon_id, limit)
    ]


def _learnset(session: Session, pokemon_id: int) -> list[LearnedMove]:
    rows = session.execute(
        select(Move.name, Type.name, Move.damage_class, Move.power)
        .add_columns(
            Move.accuracy, Move.pp, Move.short_effect, PokemonMove.method, PokemonMove.level
        )
        .join(PokemonMove, PokemonMove.move_id == Move.id)
        .join(Type, Type.id == Move.type_id)
        .where(PokemonMove.pokemon_id == pokemon_id)
        .order_by(PokemonMove.method, PokemonMove.level.nulls_first(), Move.name)
    )
    return [
        LearnedMove(
            name=n,
            type=t,
            damage_class=dc,
            power=pw,
            accuracy=acc,
            pp=pp,
            short_effect=eff,
            method=m,
            level=lv,
        )
        for n, t, dc, pw, acc, pp, eff, m, lv in rows
    ]


def get_matchups(session: Session, name_or_id: str | int) -> Matchups | None:
    p = _resolve(session, name_or_id)
    if p is None:
        return None
    return _matchups(derived.load_battle_data(session), p.id)


def get_counters(
    session: Session, name_or_id: str | int, limit: int = 5, include_legendary: bool = False
) -> list[CounterRef]:
    p = _resolve(session, name_or_id)
    if p is None:
        return []
    data = derived.load_battle_data(session)
    return _counters(data, p.id, max(1, min(limit, 20)), include_legendary)


def _matchup_hit(data: derived.BattleData, attacker: int, defender: int) -> MatchupHit:
    hit = derived.best_hit(data, attacker, defender)
    return MatchupHit(
        move=hit.move,
        move_type=data.type_names.get(hit.type_id) if hit.type_id else None,
        multiplier=hit.multiplier,
        damage_pct=hit.damage_pct,
        hits_to_ko=math.ceil(100 / hit.damage_pct) if hit.damage_pct > 0 else None,
    )


def get_matchup(session: Session, name_or_id: str | int, opponent: str | int) -> HeadToHead | None:
    p, o = _resolve(session, name_or_id), _resolve(session, opponent)
    if p is None or o is None:
        return None
    data = derived.load_battle_data(session)

    def stab_vs(attacker: int, defender: int) -> dict[str, float]:
        defenders = data.pokemon_types[defender]
        return {
            data.type_names[t]: derived.multiplier(data.efficacy, t, defenders)
            for t in data.pokemon_types[attacker]
        }

    return HeadToHead(
        pokemon=p.name,
        opponent=o.name,
        pokemon_id=p.id,
        opponent_id=o.id,
        pokemon_types=[data.type_names[t] for t in data.pokemon_types[p.id]],
        opponent_types=[data.type_names[t] for t in data.pokemon_types[o.id]],
        pokemon_best_hit=_matchup_hit(data, p.id, o.id),
        opponent_best_hit=_matchup_hit(data, o.id, p.id),
        pokemon_speed=data.stats[p.id].speed,
        opponent_speed=data.stats[o.id].speed,
        pokemon_stab_vs_opponent=stab_vs(p.id, o.id),
        opponent_stab_vs_pokemon=stab_vs(o.id, p.id),
    )


def get_similar(session: Session, name_or_id: str | int, limit: int = 5) -> list[SimilarRef]:
    p = _resolve(session, name_or_id)
    if p is None:
        return []
    return _similar(derived.load_battle_data(session), p.id, max(1, min(limit, 20)))


def pokemon_by_archetype(session: Session, archetype: str) -> list[PokemonSummary]:
    data = derived.load_battle_data(session)
    slug = normalize_name(archetype)
    ids = [pid for pid, s in data.stats.items() if slug in derived.archetypes(s)]
    return _summaries(session, select(Pokemon).where(Pokemon.id.in_(ids)).order_by(Pokemon.id))


def type_effectiveness(session: Session, attacking: str, defending: Sequence[str]) -> float | None:
    """Multiplier of an `attacking`-type move against a Pokémon with the `defending` types."""
    data = derived.load_battle_data(session)
    by_name = {name: tid for tid, name in data.type_names.items()}
    attack = by_name.get(normalize_name(attacking))
    defenders = [by_name.get(normalize_name(d)) for d in defending]
    if attack is None or not defenders or any(d is None for d in defenders):
        return None
    return derived.multiplier(data.efficacy, attack, [d for d in defenders if d is not None])


def get_move(session: Session, name: str) -> MoveDetail | None:
    move = session.scalar(select(Move).where(Move.name == normalize_name(name)))
    if move is None:
        return None
    type_name = session.scalar(select(Type.name).where(Type.id == move.type_id))
    learner_ids = select(PokemonMove.pokemon_id).where(PokemonMove.move_id == move.id)
    learners = select(Pokemon).where(Pokemon.id.in_(learner_ids)).order_by(Pokemon.id)
    return MoveDetail(
        name=move.name,
        type=type_name or "unknown",
        damage_class=move.damage_class,
        power=move.power,
        accuracy=move.accuracy,
        pp=move.pp,
        short_effect=move.short_effect,
        learned_by=_summaries(session, learners),
    )


def search_pokemon(
    session: Session,
    *,
    types: Sequence[str] = (),
    ability: str | None = None,
    move: str | None = None,
    egg_group: str | None = None,
    habitat: str | None = None,
    color: str | None = None,
    shape: str | None = None,
    min_stats: dict[StatName, int] | None = None,
    max_stats: dict[StatName, int] | None = None,
    sort_by: StatName | None = None,
    descending: bool = True,
    limit: int = 20,
) -> list[PokemonSummary]:
    """Filter by types (all must match), ability, move, traits, and stat bounds; rank by a stat."""
    stmt = select(Pokemon).join(Stats, Stats.pokemon_id == Pokemon.id)

    for type_name in types:
        stmt = stmt.where(
            Pokemon.id.in_(
                select(PokemonType.pokemon_id)
                .join(Type, Type.id == PokemonType.type_id)
                .where(Type.name == normalize_name(type_name))
            )
        )
    if ability:
        stmt = stmt.where(
            Pokemon.id.in_(
                select(PokemonAbility.pokemon_id)
                .join(Ability, Ability.id == PokemonAbility.ability_id)
                .where(Ability.name == normalize_name(ability))
            )
        )
    if move:
        stmt = stmt.where(
            Pokemon.id.in_(
                select(PokemonMove.pokemon_id)
                .join(Move, Move.id == PokemonMove.move_id)
                .where(Move.name == normalize_name(move))
            )
        )
    if egg_group:
        stmt = stmt.where(
            Pokemon.id.in_(
                select(PokemonEggGroup.pokemon_id)
                .join(EggGroup, EggGroup.id == PokemonEggGroup.egg_group_id)
                .where(EggGroup.name == normalize_name(egg_group))
            )
        )
    for column, value in (
        (Pokemon.habitat, habitat),
        (Pokemon.color, color),
        (Pokemon.shape, shape),
    ):
        if value:
            stmt = stmt.where(column == normalize_name(value))
    for stat, value in (min_stats or {}).items():
        stmt = stmt.where(getattr(Stats, stat) >= value)
    for stat, value in (max_stats or {}).items():
        stmt = stmt.where(getattr(Stats, stat) <= value)

    if sort_by:
        column = getattr(Stats, sort_by)
        stmt = stmt.order_by(column.desc() if descending else column.asc(), Pokemon.id)
    else:
        stmt = stmt.order_by(Pokemon.id)

    return _summaries(session, stmt.limit(max(1, min(limit, MAX_LIMIT))))


def get_ability(session: Session, name: str) -> AbilityDetail | None:
    ability = session.scalar(select(Ability).where(Ability.name == normalize_name(name)))
    if ability is None:
        return None
    holders = (
        select(Pokemon)
        .join(PokemonAbility, PokemonAbility.pokemon_id == Pokemon.id)
        .where(PokemonAbility.ability_id == ability.id)
        .order_by(Pokemon.id)
    )
    return AbilityDetail(
        name=ability.name, short_effect=ability.short_effect, pokemon=_summaries(session, holders)
    )


def get_type(session: Session, name: str) -> TypeDetail | None:
    type_ = session.scalar(select(Type).where(Type.name == normalize_name(name)))
    if type_ is None:
        return None
    members = (
        select(Pokemon)
        .join(PokemonType, PokemonType.pokemon_id == Pokemon.id)
        .where(PokemonType.type_id == type_.id)
        .order_by(Pokemon.id)
    )
    return TypeDetail(name=type_.name, pokemon=_summaries(session, members))


def get_evolution_chain(session: Session, name_or_id: str | int) -> EvolutionChain | None:
    p = _resolve(session, name_or_id)
    if p is None or p.evolution_chain_id is None:
        return None
    members = (
        select(Pokemon)
        .where(Pokemon.evolution_chain_id == p.evolution_chain_id)
        .order_by(Pokemon.id)
    )
    pokemon = _summaries(session, members)
    ids = [m.id for m in pokemon]
    return EvolutionChain(
        chain_id=p.evolution_chain_id,
        pokemon=pokemon,
        steps=_steps(session, Evolution.from_pokemon_id.in_(ids)),
    )


def count_by_type(session: Session) -> list[TypeCount]:
    rows = session.execute(
        select(Type.name, func.count(PokemonType.pokemon_id))
        .join(PokemonType, PokemonType.type_id == Type.id)
        .group_by(Type.name)
        .order_by(func.count(PokemonType.pokemon_id).desc(), Type.name)
    )
    return [TypeCount(type=name, count=count) for name, count in rows]


def stat_summary(session: Session, stat: StatName, type: str | None = None) -> StatAggregate:
    column = getattr(Stats, stat)
    stmt = select(func.count(), func.avg(column), func.min(column), func.max(column))
    if type:
        stmt = (
            stmt.join(PokemonType, PokemonType.pokemon_id == Stats.pokemon_id)
            .join(Type, Type.id == PokemonType.type_id)
            .where(Type.name == normalize_name(type))
        )
    count, avg, low, high = session.execute(stmt.select_from(Stats)).one()
    return StatAggregate(
        stat=stat,
        type=normalize_name(type) if type else None,
        count=count,
        average=round(float(avg or 0), 1),
        minimum=low or 0,
        maximum=high or 0,
    )
