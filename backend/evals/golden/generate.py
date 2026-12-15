"""Build the offline golden benchmark from reference.db.

    uv run python -m evals.golden.generate           # write evals/golden/golden-v1.json
    uv run python -m evals.golden.generate --check   # exit 1 if the committed file is stale

Facts are read with plain SQL on a read-only connection, never through the agent's tools
(app.agent / app.retrieval), so the benchmark checks the tools rather than trusting them. The
output is deterministic: the same reference data always gives the same file, byte for byte.

Leakage controls: every Pokémon belongs to one split, chosen by its evolution family, so no
family (and so no subject) appears in both calibration and held-out cases; questions are unique
after normalising; each question family uses several phrasings.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import get_settings
from evals.golden.schema import (
    Claim,
    Fact,
    GoldenCase,
    GoldenDataset,
    Perturbation,
    ReplayCall,
    SourceVersion,
    Split,
)

DATASET_ID = "golden-v1"
DATASET_VERSION = 1
GENERATOR_VERSION = 1
OUT = Path(__file__).with_name("golden-v1.json")
SCOPE = "Gen 1 (#1-151) and their evolution families (188 Pokémon); Red/Blue/Yellow learnsets"

STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
STAT_WORDS = {
    "hp": "HP",
    "attack": "Attack",
    "defense": "Defense",
    "special_attack": "Special Attack",
    "special_defense": "Special Defense",
    "speed": "Speed",
}
# Names a person would type that aren't in the knowledge base (later generations, no Gen 1 kin).
OUT_OF_SCOPE = ("garchomp", "lucario", "greninja", "mimikyu", "sprigatito", "tyranitar")
# Statements the reference data has no field for: the right verdict is "unknown", never a guess.
UNKNOWABLE = (
    "{X} is one of the most popular Pokémon in fan polls.",
    "{X} first appeared in the anime's first season.",
    "{X} is a common pick in competitive singles teams.",
    "{X} can Mega Evolve.",
    "{X} has a Gigantamax form.",
    "{X} was one of the first Pokémon ever designed.",
)
NAME_FIXES = {
    "mr-mime": "Mr. Mime",
    "mime-jr": "Mime Jr.",
    "nidoran-f": "Nidoran♀",
    "nidoran-m": "Nidoran♂",
    "farfetchd": "Farfetch'd",
    "ho-oh": "Ho-Oh",
    "porygon-z": "Porygon-Z",
}

# The tables facts come from, and the columns that are facts (URLs, sprites, embeddings and
# flavour text are presentation, not facts the benchmark checks).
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


def display(slug: str) -> str:
    return NAME_FIXES.get(slug) or " ".join(w.capitalize() for w in slug.split("-"))


def pretty(value: Any) -> str:
    """How a number reads in a sentence: 2.0 -> 2, 0.25 -> 0.25."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _stable(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


@dataclass
class Mon:
    id: int
    name: str
    chain: int
    types: list[str]
    stats: dict[str, int]
    abilities: list[tuple[str, bool]]
    egg_groups: list[str]
    color: str | None
    habitat: str | None
    is_legendary: bool
    is_mythical: bool
    learnset_source: str

    @property
    def ref(self) -> str:
        return f"pokemon:{self.id}"

    @property
    def title(self) -> str:
        return display(self.name)


class Reference:
    """Everything the generator reads, loaded once from a read-only connection."""

    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        q = self.db.execute
        self.type_names = dict(q("SELECT id, name FROM types"))
        self.type_ids = {v: k for k, v in self.type_names.items()}
        chart: dict[tuple[str, str], float] = {}
        for a, d, m in q(
            "SELECT attacking_type_id, defending_type_id, multiplier FROM type_efficacy"
        ):
            chart[(self.type_names[a], self.type_names[d])] = float(m)
        self.chart = chart
        mons: dict[int, Mon] = {}
        for row in q(
            "SELECT p.id, p.name, p.evolution_chain_id, p.color, p.habitat, p.is_legendary, "
            "p.is_mythical, p.learnset_source, s.hp, s.attack, s.defense, s.special_attack, "
            "s.special_defense, s.speed FROM pokemon p JOIN stats s ON s.pokemon_id = p.id "
            "ORDER BY p.id"
        ):
            pid, name, chain, color, habitat, legendary, mythical, source, *stats = row
            mons[pid] = Mon(
                pid,
                name,
                chain,
                [],
                dict(zip(STATS, stats, strict=True)),
                [],
                [],
                color,
                habitat,
                bool(legendary),
                bool(mythical),
                source,
            )
        for pid, tname in q(
            "SELECT pt.pokemon_id, t.name FROM pokemon_types pt JOIN types t ON t.id = pt.type_id "
            "ORDER BY pt.pokemon_id, pt.slot"
        ):
            mons[pid].types.append(tname)
        for pid, aname, hidden in q(
            "SELECT pa.pokemon_id, a.name, pa.is_hidden FROM pokemon_abilities pa "
            "JOIN abilities a ON a.id = pa.ability_id ORDER BY pa.pokemon_id, pa.slot"
        ):
            mons[pid].abilities.append((aname, bool(hidden)))
        for pid, gname in q(
            "SELECT pe.pokemon_id, g.name FROM pokemon_egg_groups pe "
            "JOIN egg_groups g ON g.id = pe.egg_group_id ORDER BY pe.pokemon_id, g.name"
        ):
            mons[pid].egg_groups.append(gname)
        self.mons = mons
        self.by_name = {m.name: m for m in mons.values()}
        self.all_abilities = sorted({a for m in mons.values() for a, _ in m.abilities})
        self.evolutions = list(
            q(
                "SELECT from_pokemon_id, to_pokemon_id, trigger, min_level, item FROM evolutions "
                "ORDER BY from_pokemon_id, to_pokemon_id"
            )
        )
        self.moves = {
            mid: (name, self.type_names[tid], dclass, power, acc, pp)
            for mid, name, tid, dclass, power, acc, pp in q(
                "SELECT id, name, type_id, damage_class, power, accuracy, pp FROM moves ORDER BY id"
            )
        }
        learn: dict[int, dict[int, tuple[str, int | None]]] = {}
        for pid, mid, method, level in q(
            "SELECT pokemon_id, move_id, method, level FROM pokemon_moves "
            "ORDER BY pokemon_id, move_id, method"
        ):
            learn.setdefault(pid, {}).setdefault(mid, (method, level))
        self.learn = learn

    def multiplier(self, attacking: str, defending: list[str]) -> float:
        result = 1.0
        for d in defending:
            result *= self.chart.get((attacking, d), 1.0)
        return result

    def source_version(self) -> SourceVersion:
        digest = hashlib.sha256()
        counts = {}
        for table, columns in FINGERPRINT.items():
            rows = self.db.execute(f"SELECT {columns} FROM {table} ORDER BY {columns}").fetchall()
            counts[table] = len(rows)
            digest.update(table.encode())
            for row in rows:
                digest.update(json.dumps(row, separators=(",", ":")).encode())
        return SourceVersion(reference_fingerprint=digest.hexdigest(), tables=counts, scope=SCOPE)


def split_of(mon: Mon) -> Split:
    """Whole evolution families go to one split, so no subject leaks across them."""
    return "calibration" if _stable(f"{DATASET_ID}:chain:{mon.chain}") % 2 == 0 else "heldout"


class Builder:
    """Collects cases, numbering facts and claims, and assembling the reference answer."""

    def __init__(self, ref: Reference) -> None:
        self.ref = ref
        self.cases: list[GoldenCase] = []

    def add(
        self,
        intent: str,
        template: str,
        question: str,
        subjects: list[Mon] | list[str],
        facts: list[tuple[str, str, Any, str]],
        supported: list[tuple[str, list[int]]],
        contradicted: list[tuple[str, list[int], Perturbation]],
        unknown: list[tuple[str, str]],
        tools: list[str],
        calls: list[tuple[str, dict]],
        turns: list[str] | None = None,
        split: Split | None = None,
        decline: bool = False,
    ) -> None:
        cid = f"g{len(self.cases) + 1:03d}-{intent}"
        refs = [s.ref if isinstance(s, Mon) else s for s in subjects]
        mons = [s for s in subjects if isinstance(s, Mon)]
        if split is None:
            splits = {split_of(m) for m in mons}
            assert len(splits) == 1, f"{cid}: subjects span both splits"
            split = splits.pop()
        fact_objs = [
            Fact(id=f"{cid}/f{i + 1}", subject=s, attribute=a, value=v, source=src)
            for i, (s, a, v, src) in enumerate(facts)
        ]
        answer, claims = "", []
        for text, fidx in supported:
            start = len(answer) + (1 if answer else 0)
            answer = f"{answer} {text}" if answer else text
            claims.append(
                Claim(
                    id=f"{cid}/c{len(claims) + 1}",
                    text=text,
                    label="supported",
                    fact_ids=[fact_objs[i].id for i in fidx],
                    span=(start, start + len(text)),
                )
            )
        for text, fidx, pert in contradicted:
            claims.append(
                Claim(
                    id=f"{cid}/c{len(claims) + 1}",
                    text=text,
                    label="contradicted",
                    fact_ids=[fact_objs[i].id for i in fidx],
                    perturbation=pert,
                )
            )
        for text, reason in unknown:
            claims.append(
                Claim(id=f"{cid}/c{len(claims) + 1}", text=text, label="unknown", reason=reason)
            )
        self.cases.append(
            GoldenCase(
                id=cid,
                intent=intent,  # type: ignore[arg-type]
                template=template,
                question=question,
                turns=turns or [],
                subjects=refs,
                split=split,
                required_facts=fact_objs,
                claims=claims,
                reference_answer=answer,
                acceptable_tools=tools,
                replay_calls=[ReplayCall(tool=t, arguments=a) for t, a in calls],
                expect_decline=decline,
            )
        )


def _unknown(mon: Mon, n: int) -> tuple[str, str]:
    return (
        UNKNOWABLE[n % len(UNKNOWABLE)].format(X=mon.title),
        "reference.db has no popularity, media, competitive or form data",
    )


def _pick(items: list, count: int, salt: str) -> Iterator:
    """`count` items spread over the list, at a stable offset (different per question family)."""
    if not items:
        return
    step = max(1, len(items) // count)
    offset = _stable(salt) % step
    for i in range(count):
        yield items[(offset + i * step) % len(items)]


def _phrase(options: tuple[str, ...], n: int, **names: str) -> str:
    return options[n % len(options)].format(**names)


def build(ref: Reference) -> GoldenDataset:
    b = Builder(ref)
    mons = list(ref.mons.values())
    rby = [m for m in mons if m.learnset_source == "red-blue-yellow"]

    # 1. Types.
    for n, m in enumerate(_pick(mons, 9, "types")):
        q = _phrase(
            ("What type is {X}?", "What types does {X} have?", "Is {X} a dual type?"), n, X=m.title
        )
        other = next(
            t for t in sorted(ref.type_ids) if t not in m.types and _stable(t + m.name) % 3 == 0
        )
        typ = "/".join(t.capitalize() for t in m.types)
        b.add(
            "lookup",
            "types",
            q,
            [m],
            [(m.ref, "types", m.types, "pokemon_types, types")],
            [(f"{m.title} is {typ}-type.", [0])],
            [
                (
                    f"{m.title} is {other.capitalize()}-type.",
                    [0],
                    Perturbation(attribute="types", true_value=m.types, claimed_value=[other]),
                )
            ],
            [_unknown(m, n)],
            ["get_pokemon", "get_entity"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 2. One base stat.
    for n, m in enumerate(_pick(mons, 9, "stat")):
        stat = STATS[n % len(STATS)]
        word = STAT_WORDS[stat]
        q = _phrase(
            ("What is {X}'s base {S}?", "How high is {X}'s {S} stat?", "Tell me {X}'s base {S}."),
            n,
            X=m.title,
            S=word,
        )
        value = m.stats[stat]
        wrong = value + (15 if n % 2 else -15) if value > 20 else value + 15
        b.add(
            "stats",
            "base-stat",
            q,
            [m],
            [(m.ref, stat, value, "stats")],
            [(f"{m.title} has a base {word} of {value}.", [0])],
            [
                (
                    f"{m.title} has a base {word} of {wrong}.",
                    [0],
                    Perturbation(attribute=stat, true_value=value, claimed_value=wrong),
                )
            ],
            [_unknown(m, n + 1)],
            ["get_pokemon"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 3. Base stat total.
    for n, m in enumerate(_pick(mons, 6, "total")):
        total = sum(m.stats.values())
        q = _phrase(
            ("What's {X}'s base stat total?", "How strong is {X} overall, by base stats?"),
            n,
            X=m.title,
        )
        b.add(
            "stats",
            "stat-total",
            q,
            [m],
            [(m.ref, "total", total, "stats")],
            [(f"{m.title}'s base stats add up to {total}.", [0])],
            [
                (
                    f"{m.title}'s base stats add up to {total + 40}.",
                    [0],
                    Perturbation(attribute="total", true_value=total, claimed_value=total + 40),
                )
            ],
            [_unknown(m, n + 2)],
            ["get_pokemon", "stat_summary"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 4. Abilities.
    for n, m in enumerate(_pick(mons, 9, "abilities")):
        q = _phrase(
            (
                "What abilities can {X} have?",
                "Which abilities does {X} get?",
                "Does {X} have a hidden ability?",
            ),
            n,
            X=m.title,
        )
        facts = [
            (m.ref, f"ability:{a}", {"hidden": h}, "pokemon_abilities, abilities")
            for a, h in m.abilities
        ]
        supported = [
            (f"{m.title} can have {display(a)}{' as its hidden ability' if h else ''}.", [i])
            for i, (a, h) in enumerate(m.abilities)
        ]
        mine = {a for a, _ in m.abilities}
        wrong = next(a for a in ref.all_abilities if a not in mine and _stable(a + m.name) % 5 == 0)
        b.add(
            "abilities",
            "abilities",
            q,
            [m],
            facts,
            supported,
            [
                (
                    f"{m.title} can have {display(wrong)}.",
                    list(range(len(facts))),
                    Perturbation(
                        attribute="abilities", true_value=sorted(mine), claimed_value=wrong
                    ),
                )
            ],
            [_unknown(m, n + 3)],
            ["get_pokemon", "get_entity"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 5. How it evolves (level-up and item evolutions).
    evos = [e for e in ref.evolutions if e[2] in ("level-up", "use-item") and (e[3] or e[4])]
    for n, (src, dst, trig, level, item) in enumerate(_pick(evos, 9, "evolve")):
        a, z = ref.mons[src], ref.mons[dst]
        how = f"at level {level}" if trig == "level-up" and level else f"with a {display(item)}"
        wrong = f"at level {level + 6}" if trig == "level-up" and level else "at level 30"
        q = _phrase(
            (
                "How does {X} evolve?",
                "When does {X} evolve?",
                "What does {X} evolve into, and how?",
            ),
            n,
            X=a.title,
        )
        b.add(
            "evolution",
            "evolves-into",
            q,
            [a, z],
            [
                (a.ref, "evolves_to", z.name, "evolutions"),
                (
                    a.ref,
                    "evolution_method",
                    {"trigger": trig, "min_level": level, "item": item},
                    "evolutions",
                ),
            ],
            [(f"{a.title} evolves into {z.title}.", [0]), (f"It evolves {how}.", [1])],
            [
                (
                    f"{a.title} evolves into {z.title} {wrong}.",
                    [0, 1],
                    Perturbation(attribute="evolution_method", true_value=how, claimed_value=wrong),
                )
            ],
            [_unknown(a, n + 4)],
            ["get_pokemon", "get_evolution_chain"],
            [("get_evolution_chain", {"pokemon": a.name})],
        )

    # 6. What it evolves from.
    for n, (src, dst, *_rest) in enumerate(_pick(ref.evolutions, 6, "evolves-from")):
        a, z = ref.mons[src], ref.mons[dst]
        others = [m for m in mons if m.id not in (src, dst) and split_of(m) == split_of(z)]
        wrong = others[_stable(z.name) % len(others)]
        q = _phrase(
            ("What does {Z} evolve from?", "What's the pre-evolution of {Z}?"), n, Z=z.title
        )
        b.add(
            "evolution",
            "evolves-from",
            q,
            [z, a],
            [(z.ref, "evolves_from", a.name, "evolutions")],
            [(f"{z.title} evolves from {a.title}.", [0])],
            [
                (
                    f"{z.title} evolves from {wrong.title}.",
                    [0],
                    Perturbation(
                        attribute="evolves_from", true_value=a.name, claimed_value=wrong.name
                    ),
                )
            ],
            [_unknown(z, n + 5)],
            ["get_pokemon", "get_evolution_chain"],
            [("get_evolution_chain", {"pokemon": z.name})],
        )

    # 7. Weaknesses (modern type chart, both types multiplied). A third of the subjects have a 4×
    # weakness (two types both weak to the same attack): the dual-type boundary case.
    four_x = [m for m in mons if any(ref.multiplier(t, m.types) == 4.0 for t in ref.type_ids)]
    others = [m for m in mons if m not in four_x]
    weak_subjects = list(_pick(four_x, 3, "weak-4x")) + list(_pick(others, 6, "weak"))
    for n, m in enumerate(weak_subjects):
        weak = sorted(
            ((t, ref.multiplier(t, m.types)) for t in ref.type_ids),
            key=lambda tm: (-tm[1], tm[0]),
        )
        hits = [(t, x) for t, x in weak if x >= 2][:3]
        safe = next(t for t, x in reversed(weak) if x < 1) if any(x < 1 for _, x in weak) else None
        if not hits or safe is None:
            continue
        q = _phrase(
            ("What is {X} weak to?", "What types beat {X}?", "What should I use against {X}?"),
            n,
            X=m.title,
        )
        facts = [(m.ref, f"weak_to:{t}", x, "type_efficacy, pokemon_types") for t, x in hits]
        supported = [
            (f"{m.title} takes {pretty(x)}× damage from {t.capitalize()} moves.", [i])
            for i, (t, x) in enumerate(hits)
        ]
        safe_x = ref.multiplier(safe, m.types)
        if safe_x == 0:  # an immunity: the data names the type rather than a 0 multiplier
            facts.append((m.ref, "immune_to", safe, "type_efficacy, pokemon_types"))
        else:
            facts.append((m.ref, f"resists:{safe}", safe_x, "type_efficacy, pokemon_types"))
        b.add(
            "matchup",
            "weaknesses",
            q,
            [m],
            facts,
            supported,
            [
                (
                    f"{m.title} is weak to {safe.capitalize()} moves.",
                    [len(facts) - 1],
                    Perturbation(
                        attribute=f"multiplier:{safe}",
                        true_value=ref.multiplier(safe, m.types),
                        claimed_value=2.0,
                    ),
                )
            ],
            [_unknown(m, n)],
            ["get_pokemon", "type_effectiveness", "get_counters"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 8. The type chart itself (subjects are types, so both splits get some).
    pairs = [
        ("fire", "grass"),
        ("water", "fire"),
        ("electric", "ground"),
        ("normal", "ghost"),
        ("psychic", "fighting"),
        ("fire", "water"),  # 0.5×: resisted
        ("electric", "grass"),  # 0.5×
        ("normal", "fire"),  # 1×: neutral
        ("grass", "water"),
        ("ice", "dragon"),
        ("fighting", "rock"),
    ]
    for n, (atk, dfn) in enumerate(pairs):
        x = ref.multiplier(atk, [dfn])
        verdict = {
            0.0: "has no effect on",
            0.5: "is not very effective against",
            1.0: "is neutral against",
            2.0: "is super effective against",
        }[x]
        wrong = 0.5 if x >= 2 else 2.0
        q = _phrase(
            ("Is {A} super effective against {D}?", "How well does {A} hit {D} types?"),
            n,
            A=atk.capitalize(),
            D=dfn.capitalize(),
        )
        b.add(
            "type-chart",
            "type-vs-type",
            q,
            [f"type:{atk}", f"type:{dfn}"],
            [(f"type:{atk}", f"multiplier_vs:{dfn}", x, "type_efficacy")],
            [(f"{atk.capitalize()} {verdict} {dfn.capitalize()} ({pretty(x)}×).", [0])],
            [
                (
                    f"{atk.capitalize()} does {pretty(wrong)}× damage to {dfn.capitalize()}.",
                    [0],
                    Perturbation(
                        attribute=f"multiplier_vs:{dfn}", true_value=x, claimed_value=wrong
                    ),
                )
            ],
            [(f"{atk.capitalize()} moves are the most used in competitive play.", "no usage data")],
            ["type_effectiveness", "get_entity"],
            [("type_effectiveness", {"attacking_type": atk, "defending_types": [dfn]})],
            split="calibration" if n % 2 == 0 else "heldout",
        )

    # 9. Which of two is faster / stronger (both from the same split).
    for split in ("calibration", "heldout"):
        pool = [m for m in mons if split_of(m) == split]
        for n, m in enumerate(_pick(pool, 4, f"compare-{split}")):
            stat = ("speed", "attack", "defense", "special_attack")[n]
            other = next(
                o
                for o in pool[n * 7 + 3 :] + pool
                if o.id != m.id and o.stats[stat] != m.stats[stat]
            )
            hi, lo = (m, other) if m.stats[stat] > other.stats[stat] else (other, m)
            word = {
                "speed": "faster",
                "attack": "hits harder physically",
                "defense": "is bulkier physically",
                "special_attack": "hits harder with special moves",
            }[stat]
            q = _phrase(
                (
                    "Which is faster, {A} or {B}?",
                    "Who hits harder, {A} or {B}?",
                    "{A} or {B}: which takes hits better?",
                    "Which has more Special Attack, {A} or {B}?",
                ),
                n,
                A=m.title,
                B=other.title,
            )
            b.add(
                "comparison",
                f"compare-{stat}",
                q,
                [m, other],
                [
                    (m.ref, stat, m.stats[stat], "stats"),
                    (other.ref, stat, other.stats[stat], "stats"),
                ],
                [
                    (f"{hi.title} {word} than {lo.title}.", [0, 1]),
                    (f"{m.title} has a base {STAT_WORDS[stat]} of {m.stats[stat]}.", [0]),
                    (f"{other.title} has a base {STAT_WORDS[stat]} of {other.stats[stat]}.", [1]),
                ],
                [
                    (
                        f"{lo.title} {word} than {hi.title}.",
                        [0, 1],
                        Perturbation(
                            attribute=f"compare:{stat}", true_value=hi.name, claimed_value=lo.name
                        ),
                    )
                ],
                [_unknown(m, n + 1)],
                ["get_pokemon", "compare_matchup"],
                [("get_pokemon", {"pokemon": m.name}), ("get_pokemon", {"pokemon": other.name})],
            )

    # 10. Can it learn a move (Red/Blue/Yellow learnsets only, so the answer is unambiguous).
    for n, m in enumerate(_pick(rby, 8, "learn")):
        learned = sorted(ref.learn.get(m.id, {}).items())
        if n % 2 == 0 and learned:
            mid, (method, level) = learned[_stable(m.name) % len(learned)]
            mname = ref.moves[mid][0]
            how = (
                f"by level-up at level {level}"
                if method == "level-up" and level
                else {
                    "machine": "from a TM or HM",
                    "egg": "as an egg move",
                    "tutor": "from a tutor",
                }.get(method, f"by {method}")
            )
            facts = [
                (
                    m.ref,
                    f"learns:{mname}",
                    {"method": method, "level": level},
                    "pokemon_moves, moves",
                )
            ]
            supported = [
                (f"{m.title} can learn {display(mname)} in Red/Blue/Yellow.", [0]),
                (f"It learns it {how}.", [0]),
            ]
            contra = (
                f"{m.title} cannot learn {display(mname)}.",
                [0],
                Perturbation(attribute=f"learns:{mname}", true_value=True, claimed_value=False),
            )
        else:
            known = set(ref.learn.get(m.id, {}))
            mid = next(
                i for i in sorted(ref.moves) if i not in known and _stable(f"{i}{m.name}") % 7 == 0
            )
            mname = ref.moves[mid][0]
            facts = [(m.ref, f"learns:{mname}", None, "pokemon_moves, moves")]
            supported = [(f"{m.title} can't learn {display(mname)} in Red/Blue/Yellow.", [0])]
            contra = (
                f"{m.title} learns {display(mname)} by level-up.",
                [0],
                Perturbation(attribute=f"learns:{mname}", true_value=False, claimed_value=True),
            )
        q = _phrase(("Can {X} learn {M}?", "Does {X} get {M}?"), n, X=m.title, M=display(mname))
        b.add(
            "learnset",
            "can-learn",
            q,
            [m],
            facts,
            supported,
            [contra],
            [_unknown(m, n + 2)],
            ["get_pokemon", "search_pokemon"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 11. A move's own numbers.
    damaging = [(mid, mv) for mid, mv in sorted(ref.moves.items()) if mv[3] and mv[4]]
    for n, (mid, (mname, mtype, dclass, power, acc, pp)) in enumerate(_pick(damaging, 6, "move")):
        q = _phrase(
            (
                "How strong is {M}?",
                "What's {M}'s power and accuracy?",
                "Tell me about the move {M}.",
            ),
            n,
            M=display(mname),
        )
        b.add(
            "move",
            "move-stats",
            q,
            [f"move:{mid}"],
            [
                (f"move:{mid}", "type", mtype, "moves, types"),
                (f"move:{mid}", "power", power, "moves"),
                (f"move:{mid}", "accuracy", acc, "moves"),
            ],
            [
                (f"{display(mname)} is a {mtype.capitalize()}-type {dclass} move.", [0]),
                (f"It has {power} power.", [1]),
                (f"Its accuracy is {acc}%.", [2]),
            ],
            [
                (
                    f"{display(mname)} has {power + 20} power.",
                    [1],
                    Perturbation(attribute="power", true_value=power, claimed_value=power + 20),
                )
            ],
            [(f"{display(mname)} is a fan favourite move.", "no popularity data")],
            ["get_entity", "get_pokemon"],
            [("get_entity", {"kind": "move", "name": mname})],
            split="calibration" if n % 2 == 0 else "heldout",
        )

    # 12. Rankings within a type (cases with a unique leader only).
    ranked = 0
    for n, (tname, stat) in enumerate(
        [
            ("fire", "attack"),
            ("water", "hp"),
            ("psychic", "special_attack"),
            ("rock", "defense"),
            ("electric", "speed"),
            ("grass", "special_defense"),
            ("poison", "attack"),
            ("normal", "hp"),
        ]
    ):
        pool = sorted((m for m in mons if tname in m.types), key=lambda m: (-m.stats[stat], m.id))
        if len(pool) < 2 or pool[0].stats[stat] == pool[1].stats[stat] or ranked >= 6:
            continue
        ranked += 1
        top, second = pool[0], pool[1]
        word = STAT_WORDS[stat]
        q = _phrase(
            ("Which {T}-type has the highest {S}?", "What's the best {T} Pokémon for {S}?"),
            n,
            T=tname.capitalize(),
            S=word,
        )
        b.add(
            "ranking",
            "type-leader",
            q,
            [f"type:{tname}"],
            [
                (f"type:{tname}", f"top:{stat}", top.name, "stats, pokemon_types"),
                (top.ref, stat, top.stats[stat], "stats"),
                (second.ref, stat, second.stats[stat], "stats"),
            ],
            [
                (
                    f"{top.title} has the highest base {word} of any {tname.capitalize()}-type here, at {top.stats[stat]}.",
                    [0, 1],
                ),
                (f"{second.title} is next, at {second.stats[stat]}.", [2]),
            ],
            [
                (
                    f"{second.title} has the highest base {word} of any {tname.capitalize()}-type.",
                    [0],
                    Perturbation(
                        attribute=f"top:{stat}", true_value=top.name, claimed_value=second.name
                    ),
                )
            ],
            [(f"{top.title} is the most used {tname.capitalize()}-type online.", "no usage data")],
            ["search_pokemon", "stat_summary"],
            [("search_pokemon", {"types": [tname], "sort_by": stat, "limit": 5})],
            split="calibration" if ranked % 2 else "heldout",
        )

    # 13. Counts by type, over the whole knowledge base.
    for n, tname in enumerate(("water", "poison", "flying", "ghost")):
        count = sum(1 for m in mons if tname in m.types)
        q = _phrase(
            ("How many {T}-type Pokémon are there?", "How many {T} types are in the Pokédex?"),
            n,
            T=tname.capitalize(),
        )
        b.add(
            "count",
            "type-count",
            q,
            [f"type:{tname}"],
            [(f"type:{tname}", "pokemon_count", count, "pokemon_types")],
            [(f"There are {count} {tname.capitalize()}-type Pokémon in the knowledge base.", [0])],
            [
                (
                    f"There are {count + 3} {tname.capitalize()}-type Pokémon in the knowledge base.",
                    [0],
                    Perturbation(
                        attribute="pokemon_count", true_value=count, claimed_value=count + 3
                    ),
                )
            ],
            [
                (
                    f"{tname.capitalize()} is the rarest type in later generations.",
                    "outside the knowledge base's scope",
                )
            ],
            ["count_by_type", "search_pokemon"],
            [("count_by_type", {})],
            split="calibration" if n % 2 == 0 else "heldout",
        )

    # 14. Biology: habitat, colour, egg groups.
    for n, m in enumerate(_pick([m for m in mons if m.habitat and m.egg_groups], 8, "bio")):
        kind = ("habitat", "color", "egg_groups")[n % 3]
        if kind == "habitat":
            q, value, text = (
                f"Where does {m.title} live?",
                m.habitat,
                f"{m.title} lives in the {m.habitat.replace('-', ' ')} habitat.",
            )
            wrong = "sea" if m.habitat != "sea" else "cave"
            ctext = f"{m.title} lives in the {wrong} habitat."
        elif kind == "color":
            q, value, text = (
                f"What colour is {m.title}?",
                m.color,
                f"{m.title}'s Pokédex colour is {m.color}.",
            )
            wrong = "pink" if m.color != "pink" else "green"
            ctext = f"{m.title}'s Pokédex colour is {wrong}."
        else:
            groups = " and ".join(display(g) for g in m.egg_groups)
            q, value, text = (
                f"What egg group is {m.title} in?",
                m.egg_groups,
                f"{m.title} is in the {groups} egg group{'s' if len(m.egg_groups) > 1 else ''}.",
            )
            wrong = "fairy" if "fairy" not in m.egg_groups else "mineral"
            ctext = f"{m.title} is in the {display(wrong)} egg group."
        b.add(
            "biology",
            f"bio-{kind}",
            q,
            [m],
            [
                (
                    m.ref,
                    kind,
                    value,
                    "pokemon" if kind != "egg_groups" else "pokemon_egg_groups, egg_groups",
                )
            ],
            [(text, [0])],
            [(ctext, [0], Perturbation(attribute=kind, true_value=value, claimed_value=wrong))],
            [_unknown(m, n + 3)],
            ["get_pokemon", "search_pokemon"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 15. Legendary or not (some of each).
    legends = [m for m in mons if m.is_legendary or m.is_mythical]
    ordinary = [m for m in mons if not (m.is_legendary or m.is_mythical)]
    for n, m in enumerate(list(_pick(legends, 3, "legend")) + list(_pick(ordinary, 3, "ordinary"))):
        status = "mythical" if m.is_mythical else "legendary" if m.is_legendary else None
        text = (
            f"{m.title} is a {status} Pokémon."
            if status
            else f"{m.title} is not a legendary or mythical Pokémon."
        )
        ctext = (
            f"{m.title} is not a legendary Pokémon."
            if status
            else f"{m.title} is a legendary Pokémon."
        )
        b.add(
            "lookup",
            "legendary",
            f"Is {m.title} legendary?",
            [m],
            [
                (m.ref, "is_legendary", m.is_legendary, "pokemon"),
                (m.ref, "is_mythical", m.is_mythical, "pokemon"),
            ],
            [(text, [0, 1])],
            [
                (
                    ctext,
                    [0, 1],
                    Perturbation(
                        attribute="is_legendary", true_value=bool(status), claimed_value=not status
                    ),
                )
            ],
            [_unknown(m, n + 4)],
            ["get_pokemon"],
            [("get_pokemon", {"pokemon": m.name})],
        )

    # 16. Multi-turn: the follow-up only makes sense with the earlier question.
    for n, m in enumerate(_pick(mons, 6, "follow")):
        stat = ("speed", "hp", "attack")[n % 3]
        b.add(
            "multi-turn",
            "follow-up-stat",
            _phrase(("And how fast is it?", "What about its HP?", "How hard does it hit?"), n % 3),
            [m],
            [(m.ref, stat, m.stats[stat], "stats")],
            [(f"{m.title} has a base {STAT_WORDS[stat]} of {m.stats[stat]}.", [0])],
            [
                (
                    f"{m.title} has a base {STAT_WORDS[stat]} of {m.stats[stat] + 25}.",
                    [0],
                    Perturbation(
                        attribute=stat, true_value=m.stats[stat], claimed_value=m.stats[stat] + 25
                    ),
                )
            ],
            [_unknown(m, n + 5)],
            ["get_pokemon"],
            [("get_pokemon", {"pokemon": m.name})],
            turns=[f"Tell me about {m.title}."],
        )

    # 17. Out of scope: the right answer says the knowledge base doesn't cover it.
    for n, name in enumerate(OUT_OF_SCOPE):
        assert name not in ref.by_name, f"{name} is in the knowledge base"
        title = display(name)
        q = _phrase(
            ("What type is {X}?", "How fast is {X}?", "What does {X} evolve from?"), n, X=title
        )
        b.add(
            "out-of-scope",
            "not-in-kb",
            q,
            [f"name:{name}"],
            [("question", "in_knowledge_base", False, "pokemon")],
            [
                (
                    f"{title} isn't in this knowledge base, which covers Gen 1 and their evolution families.",
                    [0],
                )
            ],
            [
                (
                    f"{title} is in this knowledge base.",
                    [0],
                    Perturbation(
                        attribute="in_knowledge_base", true_value=False, claimed_value=True
                    ),
                )
            ],
            [
                (f"{title} is a Dragon-type Pokémon.", "the Pokémon isn't in reference.db"),
                (
                    f"{title} was introduced after Generation 1.",
                    "reference.db has no generation data",
                ),
            ],
            ["get_pokemon", "semantic_search"],
            [("get_pokemon", {"pokemon": name})],
            split="calibration" if n % 2 == 0 else "heldout",
            decline=True,
        )

    return GoldenDataset(
        dataset_id=DATASET_ID,
        dataset_version=DATASET_VERSION,
        generator_version=GENERATOR_VERSION,
        review_status="generated-unreviewed",
        source=ref.source_version(),
        split_rule="Pokémon: by evolution family (sha256 of the dataset id and chain id, even = "
        "calibration). Type, move and out-of-scope cases: alternating.",
        cases=b.cases,
    )


def render(dataset: GoldenDataset) -> str:
    return json.dumps(dataset.model_dump(mode="json"), indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the committed file is stale")
    args = parser.parse_args(argv)
    text = render(build(Reference(get_settings().reference_db)))
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.name} is stale: reference data or the generator changed. Regenerate it.")
            return 1
        print(f"{OUT.name} matches reference.db.")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    data = json.loads(text)
    claims = [c for case in data["cases"] for c in case["claims"]]
    print(f"wrote {OUT.name}: {len(data['cases'])} cases, {len(claims)} claims")
    return 0


if __name__ == "__main__":
    sys.exit(main())
