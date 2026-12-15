"""Relationships computed from authoritative relational data (never stored, never guessed).

- Defensive matchups: a Pokémon's weaknesses/resistances/immunities, multiplying the type chart
  across both of its types.
- Counters: Pokémon that hit a target super-effectively while taking little back, judged by the
  damaging moves each side learns in Red/Blue/Yellow (by its own types when it has no Gen 1
  learnset, i.e. later-generation family members).
- Archetypes: rule-based battle roles from base stats.
- Stat similarity: similar stat spread (correlation) at similar overall power, excluding the
  same family.
"""

import math
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Move, Pokemon, PokemonMove, PokemonType, Stats, Type, TypeEfficacy

STAT_ORDER = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")


@dataclass(frozen=True)
class StatLine:
    hp: int
    attack: int
    defense: int
    special_attack: int
    special_defense: int
    speed: int

    @property
    def total(self) -> int:
        return sum(self.vector)

    @property
    def vector(self) -> tuple[int, ...]:
        return tuple(getattr(self, s) for s in STAT_ORDER)


# Damaging moves that can't stand for "its usual hit": the user faints, or the target must be asleep.
UNRELIABLE_MOVES = ("explosion", "self-destruct", "dream-eater")


@dataclass(frozen=True)
class Attack:
    """A Pokémon's strongest learnable damaging move of one type."""

    move: str
    type_id: int
    power: int
    damage_class: str  # physical | special
    stab: bool


@dataclass(frozen=True)
class Hit:
    """One Pokémon's best attack on another. `move` is None when it was judged by its own types
    (an assumed 80-power same-type move) because it has no Gen 1 learnset.

    `damage_pct` is a rough estimate of one hit as a share of the defender's HP: standard damage
    formula at level 50, perfect IVs, no EVs, neutral natures, no items, abilities or crits.
    Good for comparing matchups, not an exact calculation.
    """

    multiplier: float
    move: str | None = None
    damage_class: str | None = None
    damage_pct: float = 0.0
    type_id: int | None = None  # the move's type (or the stand-in type)


@dataclass(frozen=True)
class Counter:
    pokemon_id: int
    offense: Hit  # the counter's best hit on the target
    threat: Hit  # the target's best hit on the counter (lower multiplier = safer)


@dataclass
class BattleData:
    """Everything the derived relationships need, loaded once per request (~100 rows each)."""

    type_names: dict[int, str]
    efficacy: dict[tuple[int, int], float]  # (attacking, defending) -> multiplier, non-1x only
    names: dict[int, str]
    chains: dict[int, int | None]
    pokemon_types: dict[int, list[int]] = field(default_factory=dict)
    stats: dict[int, StatLine] = field(default_factory=dict)
    # pokemon -> attacking type -> its strongest learnable damaging move of that type
    attacks: dict[int, dict[int, Attack]] = field(default_factory=dict)
    legendary: set[int] = field(default_factory=set)  # legendary or mythical


def load_battle_data(session: Session) -> BattleData:
    data = BattleData(
        type_names={tid: name for tid, name in session.execute(select(Type.id, Type.name))},
        efficacy={
            (a, d): float(m)
            for a, d, m in session.execute(
                select(
                    TypeEfficacy.attacking_type_id,
                    TypeEfficacy.defending_type_id,
                    TypeEfficacy.multiplier,
                )
            )
        },
        names={},
        chains={},
    )
    for pid, name, chain, legendary, mythical in session.execute(
        select(
            Pokemon.id,
            Pokemon.name,
            Pokemon.evolution_chain_id,
            Pokemon.is_legendary,
            Pokemon.is_mythical,
        )
    ):
        data.names[pid] = name
        data.chains[pid] = chain
        if legendary or mythical:
            data.legendary.add(pid)
    for pid, type_id in session.execute(
        select(PokemonType.pokemon_id, PokemonType.type_id).order_by(
            PokemonType.pokemon_id, PokemonType.slot
        )
    ):
        data.pokemon_types.setdefault(pid, []).append(type_id)
    for row in session.scalars(select(Stats)):
        data.stats[row.pokemon_id] = StatLine(*(getattr(row, s) for s in STAT_ORDER))
    damaging = session.execute(
        select(PokemonMove.pokemon_id, Move.name, Move.type_id, Move.power, Move.damage_class)
        .join(Move, Move.id == PokemonMove.move_id)
        .where(
            Move.power > 0,
            Move.damage_class != "status",
            Move.name.not_in(UNRELIABLE_MOVES),
        )
        .distinct()
    )
    for pid, move, type_id, power, damage_class in damaging:
        by_type = data.attacks.setdefault(pid, {})
        current = by_type.get(type_id)
        if current is None or (power, current.move) > (current.power, move):
            stab = type_id in data.pokemon_types.get(pid, [])
            by_type[type_id] = Attack(move, type_id, power, damage_class, stab)
    return data


# --- Type matchups -----------------------------------------------------------------------


def multiplier(efficacy: dict[tuple[int, int], float], attack: int, defenders: list[int]) -> float:
    result = 1.0
    for d in defenders:
        result *= efficacy.get((attack, d), 1.0)
    return result


def defensive_profile(data: BattleData, pokemon_id: int) -> dict[str, float]:
    """Attacking type name -> damage multiplier against this Pokémon, for every non-1x type."""
    defenders = data.pokemon_types.get(pokemon_id, [])
    profile = {}
    for type_id, type_name in sorted(data.type_names.items()):
        m = multiplier(data.efficacy, type_id, defenders)
        if m != 1.0:
            profile[type_name] = m
    return profile


def best_offense(data: BattleData, attacker_id: int, defender_id: int) -> float:
    """Highest multiplier any of the attacker's own types (STAB) achieves against the defender."""
    defenders = data.pokemon_types.get(defender_id, [])
    return max(
        (multiplier(data.efficacy, t, defenders) for t in data.pokemon_types.get(attacker_id, [])),
        default=1.0,
    )


LEVEL = 50
FALLBACK_POWER = 80  # assumed same-type move for Pokémon without a Gen 1 learnset


def _stat_at_level(base: int, hp: bool = False) -> float:
    """Level-50 stat with perfect IVs, no EVs, neutral nature."""
    core = (2 * base + 31) * LEVEL / 100
    return core + LEVEL + 10 if hp else core + 5


def _damage_pct(
    attacker: StatLine, defender: StatLine, power: int, damage_class: str, modifier: float
) -> float:
    if modifier == 0:
        return 0.0
    physical = damage_class == "physical"
    attack = _stat_at_level(attacker.attack if physical else attacker.special_attack)
    defense = _stat_at_level(defender.defense if physical else defender.special_defense)
    damage = ((2 * LEVEL / 5 + 2) * power * attack / defense / 50 + 2) * modifier
    return round(100 * damage / _stat_at_level(defender.hp, hp=True), 1)


def best_hit(data: BattleData, attacker_id: int, defender_id: int) -> Hit:
    """The attacker's most damaging learnable move against the defender (estimated damage:
    power x same-type bonus x type multiplier x attack/defence stats). Without a Gen 1 learnset,
    an 80-power move of its best own type stands in."""
    me, them = data.stats[attacker_id], data.stats[defender_id]
    defenders = data.pokemon_types.get(defender_id, [])
    attacks = data.attacks.get(attacker_id)
    if not attacks:
        damage_class = "physical" if me.attack >= me.special_attack else "special"
        attacks = {
            t: Attack("", t, FALLBACK_POWER, damage_class, True)
            for t in data.pokemon_types.get(attacker_id, [])
        }
    best: Hit | None = None
    # Equal damage (Thunder vs Blizzard) goes to the first move alphabetically: a fixed rule,
    # not whatever order the database happened to return the learnset in.
    for a in sorted(attacks.values(), key=lambda a: (a.move, a.type_id)):
        mult = multiplier(data.efficacy, a.type_id, defenders)
        pct = _damage_pct(me, them, a.power, a.damage_class, mult * (1.5 if a.stab else 1.0))
        hit = Hit(mult, a.move or None, a.damage_class, pct, a.type_id)
        if best is None or (hit.damage_pct, hit.multiplier) > (best.damage_pct, best.multiplier):
            best = hit
    return best or Hit(1.0)


def counters(
    data: BattleData, target_id: int, limit: int = 5, include_legendary: bool = False
) -> list[Counter]:
    """Ranked counters for a target.

    A counter needs a super-effective (>= 2x) hit on the target. Both sides use their best move
    from what they learn in Red/Blue/Yellow, so the target's coverage counts (Gengar's Mega Drain
    hits Golem 4x). Ranked by the damage race: share of the target's HP the counter takes per hit
    versus the share it loses, with a bonus for outspeeding. Legendary/mythical Pokémon are left
    out unless asked for, since they'd top nearly every list.
    """
    family = data.chains.get(target_id)
    target_speed = data.stats[target_id].speed
    ranked: list[tuple[float, Counter]] = []
    for pid in data.names:
        if pid == target_id or (family is not None and data.chains.get(pid) == family):
            continue
        if pid in data.legendary and not include_legendary:
            continue
        offense = best_hit(data, pid, target_id)
        if offense.multiplier < 2:
            continue
        threat = best_hit(data, target_id, pid)
        speed_bonus = 1.15 if data.stats[pid].speed > target_speed else 1.0
        score = offense.damage_pct * speed_bonus / max(threat.damage_pct, 5.0)
        ranked.append((score, Counter(pid, offense, threat)))
    ranked.sort(key=lambda r: (-r[0], r[1].pokemon_id))
    return [c for _, c in ranked[:limit]]


# --- Archetypes ---------------------------------------------------------------------------

ARCHETYPES = {
    "physical-sweeper": "Fast physical attacker",
    "special-sweeper": "Fast special attacker",
    "physical-wall": "Takes physical hits",
    "special-wall": "Takes special hits",
    "hp-tank": "Huge HP pool",
    "glass-cannon": "Hits hard, breaks easily",
    "speedster": "Outspeeds almost everything",
    "all-rounder": "No glaring weakness",
    "developing": "Low stat total; still growing",
}


def archetypes(s: StatLine) -> list[str]:
    """Rule-based roles from base stats. A Pokémon can hold several (or none)."""
    if min(s.vector) >= 80 and max(s.vector) - min(s.vector) <= 20:
        return ["all-rounder"]  # e.g. Mew: 100 across the board is balance, not four roles
    roles = []
    bulk = (s.hp + s.defense + s.special_defense) / 3
    if s.speed >= 90 and s.attack >= 90 and s.attack >= s.special_attack:
        roles.append("physical-sweeper")
    if s.speed >= 90 and s.special_attack >= 90 and s.special_attack > s.attack:
        roles.append("special-sweeper")
    if s.defense >= 100:
        roles.append("physical-wall")
    if s.special_defense >= 100:
        roles.append("special-wall")
    if s.hp >= 100:
        roles.append("hp-tank")
    if max(s.attack, s.special_attack) >= 100 and bulk < 65:
        roles.append("glass-cannon")
    if s.speed >= 110:
        roles.append("speedster")
    if not roles and s.total >= 400 and min(s.vector) >= 60:
        roles.append("all-rounder")
    if not roles and s.total < 350:
        roles.append("developing")
    return roles


# --- Stat-shape similarity ----------------------------------------------------------------


POWER_WEIGHT = 1.0  # how much a stat-total gap costs relative to a difference in shape
SAME_POWER = 30  # base-stat-total gap still described as "about the same"


@dataclass(frozen=True)
class Similar:
    pokemon_id: int
    shape: float  # correlation of the two six-stat spreads, -1..1 (internal, for ranking)
    total_diff: int  # other's base stat total minus this one's

    @property
    def shape_label(self) -> str:
        if self.shape >= 0.9:
            return "near-identical spread"
        if self.shape >= 0.75:
            return "very similar spread"
        return "similar spread" if self.shape >= 0.5 else "loosely similar spread"

    @property
    def power_label(self) -> str:
        if abs(self.total_diff) <= SAME_POWER:
            return "about as strong"
        word = "stronger" if self.total_diff > 0 else "weaker"
        return f"{word} by {abs(self.total_diff)} base stat total"


def _shape(a: tuple[int, ...], b: tuple[int, ...]) -> float:
    """Pearson correlation of two stat spreads: which stats are high and low, ignoring scale.
    Flat spreads (Ditto, Mew) only match other flat spreads."""
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    da, db = [x - ma for x in a], [y - mb for y in b]
    va, vb = sum(x * x for x in da), sum(y * y for y in db)
    if va == 0 or vb == 0:
        return 1.0 if va == vb == 0 else 0.0
    return sum(x * y for x, y in zip(da, db, strict=True)) / math.sqrt(va * vb)


def similar_stats(data: BattleData, pokemon_id: int, limit: int = 3) -> list[Similar]:
    """Pokémon with a similar stat spread *and* similar overall power, skipping the Pokémon's own
    evolution family (trivially similar). Ranked by shape correlation minus a penalty for the
    log-ratio of base stat totals, so Persian (440) no longer ranks as close to Pikachu (320)."""
    me = data.stats[pokemon_id]
    family = data.chains.get(pokemon_id)
    scored = []
    for pid, s in data.stats.items():
        if pid == pokemon_id or (family is not None and data.chains.get(pid) == family):
            continue
        shape = _shape(me.vector, s.vector)
        score = shape - POWER_WEIGHT * abs(math.log(s.total / me.total))
        scored.append((score, Similar(pid, round(shape, 3), s.total - me.total)))
    scored.sort(key=lambda r: (-r[0], r[1].pokemon_id))
    return [sim for _, sim in scored[:limit]]


def all_similar_pairs(data: BattleData, per_pokemon: int = 2) -> list[tuple[int, int, Similar]]:
    """Undirected top-k similarity edges for the whole roster, deduplicated (lower id first;
    `total_diff` is from the first Pokémon's point of view)."""
    seen: dict[tuple[int, int], Similar] = {}
    for pid in data.stats:
        for sim in similar_stats(data, pid, per_pokemon):
            a, b = sorted((pid, sim.pokemon_id))
            diff = data.stats[b].total - data.stats[a].total
            seen[(a, b)] = Similar(b, sim.shape, diff)
    return [(a, b, sim) for (a, b), sim in sorted(seen.items())]


def type_pairs(data: BattleData) -> list[tuple[int, int, float]]:
    """Every non-1x type-chart entry as (attacking, defending, multiplier)."""
    return [(a, d, m) for (a, d), m in sorted(data.efficacy.items())]
