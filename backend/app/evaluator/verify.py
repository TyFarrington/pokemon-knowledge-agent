"""Deterministic claim checks (layer L5): canonical truth and in-turn grounding.

`check(claim, facts)` answers one question against one fact index:

* against the canonical index (reference.db): is the claim true? supported / contradicted /
  unknown, with a reason;
* against the evidence index (this turn's tool results): did the agent's evidence state it?
  The same function, read as grounded (supported) / not grounded (contradicted or absent).

Unknown never becomes supported. A claim whose subject the source doesn't cover is unknown, not
false. No model is involved, and nothing here can override an exact check.
"""

from dataclasses import dataclass
from typing import Any, Literal

from app.evaluator.claims import Claim
from app.evaluator.facts import Facts

Status = Literal["supported", "contradicted", "unknown"]
METHOD = "deterministic"
CHECKER_VERSION = "checker-v1"
RELATION = {
    "super": lambda x: x >= 2,
    "resisted": lambda x: 0 < x < 1,
    "immune": lambda x: x == 0,
    "neutral": lambda x: x == 1,
}
MATCHUP_RELATION = {
    "weak": lambda x: x >= 2,
    "resistant": lambda x: 0 < x < 1,
    "immune": lambda x: x == 0,
}


@dataclass(frozen=True)
class Check:
    status: Status
    reason: str  # why, in a stable code: "match", "value_differs", "subject_not_covered", ...


def _ok(cond: bool, differs: str = "value_differs") -> Check:
    return Check("supported", "match") if cond else Check("contradicted", differs)


UNKNOWN_SUBJECT = Check("unknown", "subject_not_covered")
NOT_STATED = Check("unknown", "not_stated")


def check(claim: Claim, f: Facts) -> Check:
    handler = HANDLERS.get(claim.kind)
    if handler is None:
        return Check("unknown", "unparsed" if claim.kind == "unparsed" else "unsupported_kind")
    try:
        return handler(claim, f, claim.args)
    except (KeyError, TypeError, ValueError):
        return Check("unknown", "check_error")


def _pokemon(claim: Claim, f: Facts, table: dict) -> Any:
    if claim.subject is None or claim.subject not in table:
        return None
    return table[claim.subject]


def c_types(claim: Claim, f: Facts, a: dict) -> Check:
    actual = _pokemon(claim, f, f.types)
    if actual is None:
        return UNKNOWN_SUBJECT
    claimed = set(a["types"])
    return _ok(claimed == actual if a.get("exact") else claimed <= actual)


def c_stat(claim: Claim, f: Facts, a: dict) -> Check:
    stats = _pokemon(claim, f, f.stats)
    if stats is None or a["stat"] not in stats:
        return UNKNOWN_SUBJECT if stats is None else NOT_STATED
    stated = {stats[a["stat"]], *f.stat_alternatives.get((claim.subject, a["stat"]), set())}
    return _ok(a["value"] in stated)


def c_ability(claim: Claim, f: Facts, a: dict) -> Check:
    abilities = _pokemon(claim, f, f.abilities)
    if abilities is None:
        return UNKNOWN_SUBJECT
    if a["ability"] not in abilities:
        return Check("contradicted", "not_among_abilities")
    if a.get("hidden") is not None and abilities[a["ability"]] != a["hidden"]:
        return Check("contradicted", "hidden_flag_differs")
    return Check("supported", "match")


def c_evolves_to(claim: Claim, f: Facts, a: dict) -> Check:
    src = claim.subject
    if f.source == "reference" and (not f.knows(src or "") or not f.knows(a["to"])):
        return UNKNOWN_SUBJECT
    if (src, a["to"]) in f.evolutions:
        return Check("supported", "match")
    if f.source == "evidence" and not any(s == src or t == src for s, t in f.evolutions):
        return NOT_STATED
    return Check("contradicted", "no_such_evolution")


def c_evolves_from(claim: Claim, f: Facts, a: dict) -> Check:
    to = claim.subject
    if f.source == "reference" and (not f.knows(to or "") or not f.knows(a["from"])):
        return UNKNOWN_SUBJECT
    if (a["from"], to) in f.evolutions:
        return Check("supported", "match")
    if f.source == "evidence" and not any(t == to for _, t in f.evolutions):
        return NOT_STATED
    return Check("contradicted", "no_such_evolution")


def c_evolution_method(claim: Claim, f: Facts, a: dict) -> Check:
    step = f.evolutions.get((claim.subject, a["to"]))
    if step is None:
        if f.source == "reference" and f.knows(claim.subject or "") and f.knows(a["to"]):
            return Check("contradicted", "no_such_evolution")
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    if "min_level" in a:
        return _ok(step.get("trigger") == "level-up" and step.get("min_level") == a["min_level"])
    if "item" in a:
        return _ok(step.get("item") == a["item"])
    if "trigger" in a:
        return _ok(step.get("trigger") == a["trigger"])
    return Check("unknown", "method_not_checkable")


def c_matchup(claim: Claim, f: Facts, a: dict) -> Check:
    if claim.subject is None:
        return UNKNOWN_SUBJECT
    actual = f.pokemon_multiplier(claim.subject, a["attacking"])
    if actual is None:
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    if "multiplier" in a:
        return _ok(abs(actual - float(a["multiplier"])) < 1e-9)
    return _ok(MATCHUP_RELATION[a["relation"]](actual))


def c_type_chart(claim: Claim, f: Facts, a: dict) -> Check:
    actual = f.multiplier(a["attacking"], a["defending"])
    if actual is None:
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    if "multiplier" in a and abs(actual - float(a["multiplier"])) > 1e-9:
        return Check("contradicted", "value_differs")
    if "relation" in a and not RELATION[a["relation"]](actual):
        return Check("contradicted", "relation_differs")
    return Check("supported", "match")


def c_learns(claim: Claim, f: Facts, a: dict) -> Check:
    learnset = _pokemon(claim, f, f.learnsets)
    if learnset is None:
        return UNKNOWN_SUBJECT
    if f.source == "reference" and a["move"] not in f.moves:
        return Check("unknown", "move_not_covered")
    return _ok((a["move"] in learnset) == a["can"])


def c_learn_method(claim: Claim, f: Facts, a: dict) -> Check:
    learnset = _pokemon(claim, f, f.learnsets)
    if learnset is None:
        return UNKNOWN_SUBJECT
    if a["move"] not in learnset:
        return Check("contradicted", "not_learned")
    ways = learnset[a["move"]]
    matching = {level for method, level in ways if method == a["method"]}
    if not matching:
        return Check("contradicted", "method_differs")
    return _ok(a.get("level") is None or a["level"] in matching, "level_differs")


def c_move_attr(claim: Claim, f: Facts, a: dict) -> Check:
    move = f.moves.get(claim.subject or "")
    if move is None:
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    if move.get(a["attribute"]) is None:
        return NOT_STATED
    return _ok(move[a["attribute"]] == a["value"])


def c_rank(claim: Claim, f: Facts, a: dict) -> Check:
    pool = sorted(
        (
            (stats[a["stat"]], p)
            for p, stats in f.stats.items()
            if a["type"] in f.types.get(p, set()) and a["stat"] in stats
        ),
        key=lambda vp: -vp[0],
    )
    if not pool or claim.subject not in f.types:
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    rank = a["rank"]
    if len(pool) < rank:
        return NOT_STATED
    target = pool[rank - 1][0]
    holders = {p for v, p in pool if v == target}
    if claim.subject not in holders:
        return Check("contradicted", "not_at_that_rank")
    if a.get("value") is not None and target != a["value"]:
        return Check("contradicted", "value_differs")
    # Tied for that place: the claim's value and place are right; it just isn't alone there.
    return Check("supported", "tied" if len(holders) > 1 else "match")


def c_count(claim: Claim, f: Facts, a: dict) -> Check:
    if a["type"] not in f.type_counts:
        return NOT_STATED
    return _ok(f.type_counts[a["type"]] == a["value"])


def _single(table_name: str):
    def handler(claim: Claim, f: Facts, a: dict) -> Check:
        table = getattr(f, table_name)
        if claim.subject not in table:
            return UNKNOWN_SUBJECT
        actual = table[claim.subject]
        claimed = a["value"]
        if isinstance(actual, set):
            return _ok(set(claimed) == actual)
        return _ok(actual == claimed)

    return handler


def c_legendary(claim: Claim, f: Facts, a: dict) -> Check:
    if claim.subject not in f.legendary:
        return UNKNOWN_SUBJECT
    legendary, mythical = f.legendary[claim.subject]
    if a.get("either"):
        state = legendary or mythical
    else:
        state = mythical if a["status"] == "mythical" else legendary
    return _ok(state != a["negated"])


def c_compare(claim: Claim, f: Facts, a: dict) -> Check:
    x, y = f.stats.get(claim.subject or ""), f.stats.get(a["other"])
    if x is None or y is None:
        return UNKNOWN_SUBJECT if f.source == "reference" else NOT_STATED
    diff = (x[a["stat"]] - y[a["stat"]]) * a["direction"]
    return _ok(diff > 0)


def c_scope(claim: Claim, f: Facts, a: dict) -> Check:
    name = claim.subject or ""
    if f.source == "reference":
        return _ok(f.knows(name) == a["in_kb"])
    if name in f.not_found:
        return _ok(not a["in_kb"])
    if f.knows(name):
        return _ok(a["in_kb"])
    return NOT_STATED


HANDLERS = {
    "types": c_types,
    "stat": c_stat,
    "ability": c_ability,
    "evolves_to": c_evolves_to,
    "evolves_from": c_evolves_from,
    "evolution_method": c_evolution_method,
    "matchup": c_matchup,
    "matchup_relation": c_matchup,
    "type_chart": c_type_chart,
    "learns": c_learns,
    "learn_method": c_learn_method,
    "move_attr": c_move_attr,
    "rank": c_rank,
    "count": c_count,
    "habitat": _single("habitat"),
    "color": _single("color"),
    "egg_groups": _single("egg_groups"),
    "legendary": c_legendary,
    "compare": c_compare,
    "scope": c_scope,
}
