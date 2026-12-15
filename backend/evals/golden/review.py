"""Human review of the golden benchmark: a review pack, and the ledger of what a person
has actually checked.

    uv run python -m evals.golden.review    # write review/golden-v1-review.md

The pack shows three cases per intent (42 in all), chosen to cover boundary cases: dual types,
4× weaknesses, immunities, hidden abilities, item evolutions, negatives, close comparisons,
multi-turn and out-of-scope. For every required fact it shows the SQL that establishes it and
what that SQL returns from reference.db right now, so a reviewer can check each value.

The ledger (`human-review-v1.json`) is separate from the dataset. A case counts as human-reviewed
only when its latest review is `approved` and was made on exactly the content it has now: each
review records the case's content hash, so regenerating or editing a case voids its approval, and
a later rejection revokes an earlier approval. Everything else stays `generated-unreviewed`.
"""

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.config import get_settings
from evals.golden.replay import load
from evals.golden.schema import Fact, GoldenCase, GoldenDataset

HERE = Path(__file__).parent
PACK = HERE / "review" / "golden-v1-review.md"
LEDGER = HERE / "human-review-v1.json"
PER_INTENT = 3


class HumanReview(BaseModel):
    case_id: str
    case_hash: str  # case_content_hash() of the case as reviewed
    reviewer: str
    reviewed_at: date
    verdict: Literal["approved", "rejected", "needs-change"]
    notes: str = ""


class ReviewLedger(BaseModel):
    dataset_id: str
    dataset_version: int
    reference_fingerprint: str  # reviews only count against the data they were made on
    reviews: list[HumanReview] = []


def load_ledger(path: Path = LEDGER) -> ReviewLedger:
    return ReviewLedger.model_validate_json(path.read_text(encoding="utf-8"))


def case_content_hash(case: GoldenCase) -> str:
    """sha256 of the case's canonical JSON: everything a reviewer looked at."""
    canonical = json.dumps(case.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def human_reviewed(dataset: GoldenDataset, ledger: ReviewLedger) -> set[str]:
    """Ids of cases whose latest review is `approved` and matches the case's current content.
    Empty on any dataset or data mismatch. Later reviews of a case (by date, then by position in
    the ledger) replace earlier ones, so a rejection revokes an approval."""
    if (
        ledger.dataset_id != dataset.dataset_id
        or ledger.dataset_version != dataset.dataset_version
        or ledger.reference_fingerprint != dataset.source.reference_fingerprint
    ):
        return set()
    current = {c.id: case_content_hash(c) for c in dataset.cases}
    latest: dict[str, HumanReview] = {}
    for review in sorted(ledger.reviews, key=lambda r: r.reviewed_at):  # stable: ties keep order
        latest[review.case_id] = review
    return {
        cid
        for cid, r in latest.items()
        if r.verdict == "approved" and current.get(cid) == r.case_hash
    }


# --- Choosing the cases ---------------------------------------------------------------------


def tags(case: GoldenCase) -> set[str]:
    """What makes a case a boundary case, so the pack covers each kind."""
    out = {f"template:{case.template}"}
    for fact in case.required_facts:
        v, a = fact.value, fact.attribute
        if a == "types" and isinstance(v, list) and len(v) == 2:
            out.add("dual-type")
        if a.startswith("weak_to") and v == 4.0:
            out.add("4x-weakness")
        if a == "immune_to" or (a.startswith("multiplier_vs") and v == 0.0):
            out.add("immunity")
        if a.startswith("multiplier_vs") and v == 0.5:
            out.add("resisted")
        if a.startswith("multiplier_vs") and v == 1.0:
            out.add("neutral")
        if a.startswith("ability:") and isinstance(v, dict) and v.get("hidden"):
            out.add("hidden-ability")
        if a == "evolution_method" and isinstance(v, dict):
            out.add("item-evolution" if v.get("item") else "level-evolution")
        if a.startswith("learns:"):
            out.add("cannot-learn" if v is None else f"learns-{v.get('method')}")
        if a == "is_mythical" and v:
            out.add("mythical")
        if a == "is_legendary" and not v:
            out.add("not-legendary")
    stats = [f.value for f in case.required_facts if isinstance(f.value, int)]
    if case.intent == "comparison" and len(stats) == 2 and abs(stats[0] - stats[1]) <= 10:
        out.add("close-comparison")
    if case.turns:
        out.add("multi-turn")
    return out


def choose(dataset: GoldenDataset) -> list[GoldenCase]:
    """Per intent, greedily take the case that adds the most boundary tags not yet covered."""
    by_intent: dict[str, list[GoldenCase]] = defaultdict(list)
    for case in dataset.cases:
        by_intent[case.intent].append(case)
    chosen: list[GoldenCase] = []
    for intent in sorted(by_intent):
        pool, seen, picked = list(by_intent[intent]), set(), []
        while pool and len(picked) < PER_INTENT:
            best = max(pool, key=lambda c: (len(tags(c) - seen), c.split == "heldout", c.id))
            picked.append(best)
            seen |= tags(best)
            pool.remove(best)
        chosen += sorted(picked, key=lambda c: c.id)
    return chosen


# --- The SQL behind each fact ---------------------------------------------------------------


def _id(subject: str) -> int:
    return int(subject.split(":", 1)[1])


def sql_for(fact: Fact, case: GoldenCase) -> tuple[str, tuple]:
    a, s = fact.attribute, fact.subject
    if a == "types":
        return (
            (
                "SELECT t.name FROM pokemon_types pt JOIN types t ON t.id = pt.type_id "
                "WHERE pt.pokemon_id = ? ORDER BY pt.slot"
            ),
            (_id(s),),
        )
    if a in ("hp", "attack", "defense", "special_attack", "special_defense", "speed"):
        return (f"SELECT {a} FROM stats WHERE pokemon_id = ?", (_id(s),))
    if a == "total":
        return (
            (
                "SELECT hp + attack + defense + special_attack + special_defense + speed "
                "FROM stats WHERE pokemon_id = ?"
            ),
            (_id(s),),
        )
    if a.startswith("ability:"):
        return (
            (
                "SELECT a.name, pa.is_hidden FROM pokemon_abilities pa JOIN abilities a "
                "ON a.id = pa.ability_id WHERE pa.pokemon_id = ? ORDER BY pa.slot"
            ),
            (_id(s),),
        )
    if a in ("evolves_to", "evolution_method"):
        return (
            (
                "SELECT p.name, e.trigger, e.min_level, e.item FROM evolutions e JOIN pokemon p "
                "ON p.id = e.to_pokemon_id WHERE e.from_pokemon_id = ?"
            ),
            (_id(s),),
        )
    if a == "evolves_from":
        return (
            (
                "SELECT p.name FROM evolutions e JOIN pokemon p ON p.id = e.from_pokemon_id "
                "WHERE e.to_pokemon_id = ?"
            ),
            (_id(s),),
        )
    if a.startswith(("weak_to:", "resists:")) or a == "immune_to":
        attacking = a.split(":", 1)[1] if ":" in a else fact.value
        return (
            (
                "SELECT d.name AS defending, te.multiplier FROM type_efficacy te "
                "JOIN types t ON t.id = te.attacking_type_id JOIN types d ON d.id = te.defending_type_id "
                "WHERE t.name = ? AND te.defending_type_id IN "
                "(SELECT type_id FROM pokemon_types WHERE pokemon_id = ?)  -- missing row = 1x"
            ),
            (attacking, _id(s)),
        )
    if a.startswith("multiplier_vs:"):
        return (
            (
                "SELECT te.multiplier FROM type_efficacy te JOIN types t ON t.id = te.attacking_type_id "
                "JOIN types d ON d.id = te.defending_type_id WHERE t.name = ? AND d.name = ?"
                "  -- no row = 1x"
            ),
            (s.split(":", 1)[1], a.split(":", 1)[1]),
        )
    if a.startswith("learns:"):
        return (
            (
                "SELECT pm.method, pm.level FROM pokemon_moves pm JOIN moves m ON m.id = pm.move_id "
                "WHERE pm.pokemon_id = ? AND m.name = ?  -- no row = can't learn"
            ),
            (_id(s), a.split(":", 1)[1]),
        )
    if s.startswith("move:"):
        return (
            (
                "SELECT t.name AS type, m.damage_class, m.power, m.accuracy FROM moves m "
                "JOIN types t ON t.id = m.type_id WHERE m.id = ?"
            ),
            (_id(s),),
        )
    if a.startswith("top:"):
        stat = a.split(":", 1)[1]
        return (
            (
                f"SELECT p.name, st.{stat} FROM pokemon p JOIN stats st ON st.pokemon_id = p.id "
                "JOIN pokemon_types pt ON pt.pokemon_id = p.id JOIN types t ON t.id = pt.type_id "
                f"WHERE t.name = ? ORDER BY st.{stat} DESC, p.id LIMIT 3"
            ),
            (s.split(":", 1)[1],),
        )
    if a == "pokemon_count":
        return (
            (
                "SELECT count(*) FROM pokemon_types pt JOIN types t ON t.id = pt.type_id "
                "WHERE t.name = ?"
            ),
            (s.split(":", 1)[1],),
        )
    if a in ("habitat", "color"):
        return (f"SELECT {a} FROM pokemon WHERE id = ?", (_id(s),))
    if a == "egg_groups":
        return (
            (
                "SELECT g.name FROM pokemon_egg_groups pe JOIN egg_groups g ON g.id = pe.egg_group_id "
                "WHERE pe.pokemon_id = ? ORDER BY g.name"
            ),
            (_id(s),),
        )
    if a in ("is_legendary", "is_mythical"):
        return ("SELECT is_legendary, is_mythical FROM pokemon WHERE id = ?", (_id(s),))
    if a == "in_knowledge_base":
        name = case.subjects[0].split(":", 1)[1]
        return (
            "SELECT count(*) FROM pokemon WHERE name = ?  -- 0 = not in the knowledge base",
            (name,),
        )
    raise ValueError(f"no SQL for {a}")


def _cell(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v


def render(dataset: GoldenDataset, cases: list[GoldenCase], db: sqlite3.Connection) -> str:
    lines = [
        "# Golden benchmark v1: human review pack",
        "",
        (
            f"Dataset `{dataset.dataset_id}` v{dataset.dataset_version}, generator v{dataset.generator_version}, "
            f"reference data `{dataset.source.reference_fingerprint[:16]}…`. Generated by "
            "`python -m evals.golden.review`; do not edit by hand."
        ),
        "",
        (
            "Every label below is **generated**, not reviewed. A case becomes human-reviewed only when "
            "`human-review-v1.json` records an `approved` review for it. To review: check each fact's "
            "SQL result against the expected value, check each claim's label, then add an entry to the "
            "ledger (approved, rejected or needs-change, with notes)."
        ),
        "",
        (
            "Each case has all three kinds of claim: **supported** (the data establishes it, and it's in "
            "the reference answer), **contradicted** (one detail of a true fact changed; the change is "
            "shown) and **unknown** (reference.db has no field that could settle it)."
        ),
        "",
    ]
    for case in cases:
        lines += [
            f"## {case.id} · {case.intent} · {case.split}",
            "",
            f"Content hash (record this with your verdict): `{case_content_hash(case)}`",
            "",
            *(f"> (earlier) {t}" for t in case.turns),
            f"> **{case.question}**",
            "",
            f"Boundary tags: {', '.join(sorted(t for t in tags(case) if not t.startswith('template:'))) or 'none'}. "
            f"Template `{case.template}`. Replay: "
            + ", ".join(f"`{c.tool}({json.dumps(c.arguments)})`" for c in case.replay_calls)
            + (". **Expects a decline.**" if case.expect_decline else "."),
            "",
            "**Expected facts**",
            "",
        ]
        for fact in case.required_facts:
            sql, params = sql_for(fact, case)
            rows = db.execute(sql.split("  --")[0], params).fetchall()
            lines += [
                f"- `{fact.attribute}` of `{fact.subject}` = **{_cell(fact.value)}**",
                f"  - SQL: `{sql}` with `{list(params)}`",
                f"  - returns: `{_cell([list(r) for r in rows])}`",
            ]
        lines += [
            "",
            f"**Reference answer:** {case.reference_answer}",
            "",
            "| Label | Claim | Detail |",
            "|---|---|---|",
        ]
        for claim in case.claims:
            if claim.label == "contradicted" and claim.perturbation:
                p = claim.perturbation
                detail = (
                    f"`{p.attribute}`: true {_cell(p.true_value)}, claimed {_cell(p.claimed_value)}"
                )
            elif claim.label == "unknown":
                detail = claim.reason or ""
            else:
                detail = f"span {list(claim.span) if claim.span else '-'}"
            lines.append(f"| {claim.label} | {claim.text} | {detail} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    dataset = load()
    cases = choose(dataset)
    path = get_settings().reference_db
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    PACK.parent.mkdir(exist_ok=True)
    PACK.write_text(render(dataset, cases, db), encoding="utf-8", newline="\n")
    reviewed = human_reviewed(dataset, load_ledger())
    print(
        f"wrote {PACK.relative_to(HERE.parent.parent)}: {len(cases)} cases; human-reviewed so far: {len(reviewed)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
