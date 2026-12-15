"""Typed fact indexes for the deterministic checker.

The same shape is filled from two sources that must never be confused:

* `Facts.from_reference(session)`: canonical truth, read with plain SQL from reference.db
  (attached as `ref`), independent of the agent's tools and retrieval code.
* `Facts.from_evidence(trace)`: what the agent was actually shown this turn, read from the tool
  results the trace kept. This is grounding evidence, never truth.

A claim is checked against both separately: truth against the canonical index, grounding against
the evidence index. Names are stored as reference.db slugs (`mr-mime`, `thunder-stone`).
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.evaluator.trace import EvalTrace

STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")

# The fact tables and columns behind the canonical data version. Identical to the golden
# benchmark's fingerprint (evals/golden/generate.py), so results and fixtures can be matched.
FINGERPRINT = {
    "pokemon": "id, name, evolution_chain_id, color, shape, habitat, is_legendary, is_mythical, "
    "learnset_source",
    "stats": "pokemon_id, hp, attack, defense, special_attack, special_defense, speed",
    "types": "id, name",
    "pokemon_types": "pokemon_id, slot, type_id",
    "abilities": "id, name",
    "pokemon_abilities": "pokemon_id, ability_id, slot, is_hidden",
    "moves": "id, name, type_id, damage_class, power, accuracy, pp",
    "pokemon_moves": "pokemon_id, move_id, method, level",
    "evolutions": "from_pokemon_id, to_pokemon_id, trigger, min_level, item",
    "type_efficacy": "attacking_type_id, defending_type_id, multiplier",
    "egg_groups": "id, name",
    "pokemon_egg_groups": "pokemon_id, egg_group_id",
}


@dataclass
class Facts:
    """One source's facts. Missing keys mean "this source doesn't say", never "false"."""

    source: str  # "reference" or "evidence"
    types: dict[str, set[str]] = field(default_factory=dict)
    stats: dict[str, dict[str, int]] = field(default_factory=dict)
    # Evidence only: other values the same turn's tool output also stated for a stat (a result
    # can repeat a Pokémon, e.g. inside its evolution family). Grounded if any of them matches.
    stat_alternatives: dict[tuple[str, str], set[int]] = field(default_factory=dict)
    abilities: dict[str, dict[str, bool]] = field(default_factory=dict)  # name -> is_hidden
    evolutions: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    # Every way each move is learned: some moves come both by level-up and from a TM.
    learnsets: dict[str, dict[str, set[tuple[str, int | None]]]] = field(default_factory=dict)
    moves: dict[str, dict[str, Any]] = field(default_factory=dict)
    habitat: dict[str, str | None] = field(default_factory=dict)
    color: dict[str, str | None] = field(default_factory=dict)
    egg_groups: dict[str, set[str]] = field(default_factory=dict)
    legendary: dict[str, tuple[bool, bool]] = field(default_factory=dict)
    # Pokémon-level matchups the source states: pokemon -> attacking type -> multiplier.
    matchups: dict[str, dict[str, float]] = field(default_factory=dict)
    matchup_complete: set[str] = field(default_factory=set)  # full tables: unlisted types are 1×
    # Type-vs-types multipliers the source states: (attacking, sorted defending) -> multiplier.
    multipliers: dict[tuple[str, tuple[str, ...]], float] = field(default_factory=dict)
    type_counts: dict[str, int] = field(default_factory=dict)
    not_found: set[str] = field(default_factory=set)  # names the source says aren't covered
    # Canonical only: the full type chart, every type and every move name.
    chart: dict[tuple[str, str], float] = field(default_factory=dict)
    all_types: set[str] = field(default_factory=set)
    names_by_id: dict[int, str] = field(default_factory=dict)
    version: str | None = None  # canonical data fingerprint

    # --- Canonical truth ------------------------------------------------------------------

    @classmethod
    def from_reference(cls, session: Session) -> "Facts":
        f = cls(source="reference")
        q = lambda sql: session.execute(text(sql)).all()
        names = dict(q("SELECT id, name FROM ref.pokemon"))
        f.names_by_id = dict(names)
        type_names = dict(q("SELECT id, name FROM ref.types"))
        f.all_types = set(type_names.values())
        for pid, tid in q("SELECT pokemon_id, type_id FROM ref.pokemon_types ORDER BY slot"):
            f.types.setdefault(names[pid], set()).add(type_names[tid])
        for pid, *values in q(
            "SELECT pokemon_id, hp, attack, defense, special_attack, special_defense, speed "
            "FROM ref.stats"
        ):
            row = dict(zip(STATS, values, strict=True))
            row["total"] = sum(values)
            f.stats[names[pid]] = row
        for pid, aname, hidden in q(
            "SELECT pa.pokemon_id, a.name, pa.is_hidden FROM ref.pokemon_abilities pa "
            "JOIN ref.abilities a ON a.id = pa.ability_id"
        ):
            f.abilities.setdefault(names[pid], {})[aname] = bool(hidden)
        for src, dst, trig, level, item in q(
            "SELECT from_pokemon_id, to_pokemon_id, trigger, min_level, item FROM ref.evolutions"
        ):
            f.evolutions[(names[src], names[dst])] = {
                "trigger": trig,
                "min_level": level,
                "item": item,
            }
        move_names = {}
        # flinch_chance isn't in FINGERPRINT: that list must stay identical to the golden
        # benchmark's (evals/golden/generate.py). It's read from the same reference.db build.
        for mid, mname, tid, dclass, power, acc, flinch in q(
            "SELECT id, name, type_id, damage_class, power, accuracy, flinch_chance FROM ref.moves"
        ):
            move_names[mid] = mname
            f.moves[mname] = {
                "type": type_names[tid],
                "damage_class": dclass,
                "power": power,
                "accuracy": acc,
                "flinch": None if flinch is None else flinch > 0,
            }
        for name in names.values():
            f.learnsets[name] = {}
        for pid, mid, method, level in q(
            "SELECT pokemon_id, move_id, method, level FROM ref.pokemon_moves "
            "ORDER BY pokemon_id, move_id, method"
        ):
            f.learnsets[names[pid]].setdefault(move_names[mid], set()).add((method, level))
        for name, habitat, color, leg, myth in q(
            "SELECT name, habitat, color, is_legendary, is_mythical FROM ref.pokemon"
        ):
            f.habitat[name], f.color[name] = habitat, color
            f.legendary[name] = (bool(leg), bool(myth))
        for pid, gname in q(
            "SELECT pe.pokemon_id, g.name FROM ref.pokemon_egg_groups pe "
            "JOIN ref.egg_groups g ON g.id = pe.egg_group_id"
        ):
            f.egg_groups.setdefault(names[pid], set()).add(gname)
        for a, d, m in q(
            "SELECT attacking_type_id, defending_type_id, multiplier FROM ref.type_efficacy"
        ):
            f.chart[(type_names[a], type_names[d])] = float(m)
        for typeset in f.types.values():
            for t in typeset:
                f.type_counts[t] = f.type_counts.get(t, 0) + 1
        f.version = _fingerprint(session)
        return f

    def multiplier(self, attacking: str, defending: list[str] | set[str]) -> float | None:
        """Canonical: computed from the chart. Evidence: only what a tool stated."""
        if self.source == "reference":
            if attacking not in self.all_types or not set(defending) <= self.all_types:
                return None
            result = 1.0
            for d in defending:
                result *= self.chart.get((attacking, d), 1.0)
            return result
        return self.multipliers.get((attacking, tuple(sorted(defending))))

    def pokemon_multiplier(self, pokemon: str, attacking: str) -> float | None:
        if self.source == "reference":
            return (
                self.multiplier(attacking, self.types[pokemon]) if pokemon in self.types else None
            )
        stated = self.matchups.get(pokemon, {})
        if attacking in stated:
            return stated[attacking]
        return 1.0 if pokemon in self.matchup_complete else None

    def knows(self, pokemon: str) -> bool:
        return pokemon in self.types

    # --- Evidence -------------------------------------------------------------------------

    @classmethod
    def from_evidence(cls, trace: EvalTrace) -> "Facts":
        """What the tool results kept in `trace` stated. Cut results contribute nothing."""
        f = cls(source="evidence")
        for step in trace.steps:
            if step.kind != "tool" or step.result is None:
                continue
            if not step.ok:
                _not_found(f, step.result)
                continue
            _read(f, step.result)
        return f


def _fingerprint(session: Session) -> str:
    digest = hashlib.sha256()
    for table, columns in FINGERPRINT.items():
        rows = session.execute(text(f"SELECT {columns} FROM ref.{table} ORDER BY {columns}")).all()
        digest.update(table.encode())
        for row in rows:
            digest.update(json.dumps(list(row), separators=(",", ":")).encode())
    return digest.hexdigest()


_NOT_FOUND = re.compile(r"No Pok[ée]mon named '([^']+)'", re.IGNORECASE)


def _not_found(f: Facts, result: Any) -> None:
    for name in _NOT_FOUND.findall(str(result)):
        f.not_found.add(name.strip().lower())


def _read(f: Facts, value: Any) -> None:
    """Walk a tool result and record every fact whose shape is recognised."""
    if isinstance(value, list):
        for item in value:
            _read(f, item)
        return
    if not isinstance(value, dict):
        return
    name = value.get("name") if isinstance(value.get("name"), str) else None
    if name and isinstance(value.get("types"), list) and "damage_class" not in value:
        f.types[name] = set(value["types"])
        if isinstance(value.get("stats"), dict):
            new = {k: v for k, v in value["stats"].items() if isinstance(v, int)}
            for stat, v in f.stats.get(name, {}).items():
                if new.get(stat) not in (None, v):
                    f.stat_alternatives.setdefault((name, stat), set()).add(v)
            f.stats[name] = {**f.stats.get(name, {}), **new}
        _read_pokemon_detail(f, name, value)
    if name and "damage_class" in value:  # a move (get_entity kind=move)
        f.moves[name] = {k: value.get(k) for k in ("type", "damage_class", "power", "accuracy")}
    if {"from_pokemon", "to_pokemon"} <= value.keys():
        f.evolutions[(value["from_pokemon"], value["to_pokemon"])] = {
            k: value.get(k) for k in ("trigger", "min_level", "item")
        }
    if {"attacking", "defending", "multiplier"} <= value.keys():
        defending = (
            value["defending"] if isinstance(value["defending"], list) else [value["defending"]]
        )
        f.multipliers[(value["attacking"], tuple(sorted(defending)))] = float(value["multiplier"])
    if {"type", "count"} <= value.keys() and isinstance(value["count"], int):
        f.type_counts[value["type"]] = value["count"]
    for child in value.values():
        if isinstance(child, list | dict):
            _read(f, child)


def _read_pokemon_detail(f: Facts, name: str, p: dict) -> None:
    if isinstance(p.get("abilities"), list):
        f.abilities[name] = {
            a["name"]: bool(a.get("is_hidden")) for a in p["abilities"] if isinstance(a, dict)
        }
    for key, target in (("habitat", f.habitat), ("color", f.color)):
        if key in p:
            target[name] = p[key]
    if isinstance(p.get("egg_groups"), list):
        f.egg_groups[name] = set(p["egg_groups"])
    if "is_legendary" in p:
        f.legendary[name] = (bool(p.get("is_legendary")), bool(p.get("is_mythical")))
    matchups = p.get("matchups")
    if isinstance(matchups, dict):
        table: dict[str, float] = {}
        for group in ("weak_to", "resists"):
            for t, m in (matchups.get(group) or {}).items():
                table[t] = float(m)
        for t in matchups.get("immune_to") or []:
            table[t] = 0.0
        f.matchups[name] = table
        f.matchup_complete.add(name)  # the tool lists every non-neutral type
    moves = p.get("moves")
    if isinstance(moves, dict) and isinstance(moves.get("rows"), list):
        cols = moves.get("columns", [])
        learnset: dict[str, set[tuple[str, int | None]]] = {}
        for row in moves["rows"]:
            r = dict(zip(cols, row, strict=False))
            learnset.setdefault(r.get("name"), set()).add((r.get("method"), r.get("level")))
            f.moves.setdefault(
                r.get("name"),
                {
                    "type": r.get("type"),
                    "damage_class": r.get("class"),
                    "power": r.get("power"),
                    "accuracy": r.get("accuracy"),
                },
            )
        f.learnsets[name] = learnset
