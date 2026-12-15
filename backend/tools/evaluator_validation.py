"""Validate the deterministic evaluator against the golden benchmark and adversarial
perturbations. No model provider, no paid calls: answers are scripted, tools and reference.db
are real.

    uv run python -m tools.evaluator_validation --out ../docs/benchmarks/evaluator-validation.md

Reports, separately for the owner-reviewed and the generated golden cases:
  * claim extraction precision and recall against the annotated supported claims;
  * canonical verdict accuracy, per-class precision/recall and the confusion matrix;
  * contradiction detection recall and false-alarm rate;
  * grounding classification accuracy (replayed traces, plus no-evidence and misleading-evidence
    controls);
  * verification coverage, unknown rates, CAI on the reference answers, unscorable cases and
    timing.
Then an adversarial perturbation suite built from canonical facts (wrong stats, wrong entities,
false relationships, invented and unlearnable moves, swapped values, wrong matchups and
abilities) with an unaltered twin for every perturbation, and a small author-written phrasing set.
Nothing is filtered to flatter a number: every claim stays in its denominator.
"""

import argparse
import copy
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.db import get_engine
from app.evaluator.engine import ClaimVerdict, Evaluator
from app.evaluator.facts import Facts
from app.evaluator.trace import ToolStep
from evals.golden.generate import STAT_WORDS, display
from evals.golden.replay import load, replay
from evals.golden.review import human_reviewed, load_ledger
from evals.golden.schema import GoldenCase

LABELS = ("supported", "contradicted", "unknown")


def combine(verdicts: list[ClaimVerdict]) -> str:
    """One label for a labelled claim that extracted into several atomic claims."""
    statuses = {v.status for v in verdicts}
    if not verdicts:
        return "unknown"
    if "contradicted" in statuses:
        return "contradicted"
    if statuses == {"supported"}:
        return "supported"
    return "unknown"


def overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


@dataclass
class Cohort:
    name: str
    cases: int = 0
    gold_claims: Counter = field(default_factory=Counter)
    extracted: int = 0
    extracted_matched: int = 0
    gold_identified: int = 0
    gold_parsed: int = 0
    confusion: Counter = field(default_factory=Counter)  # (label, predicted)
    grounding: Counter = field(default_factory=Counter)  # (expected, got)
    cai: list[float | None] = field(default_factory=list)
    na: Counter = field(default_factory=Counter)
    coverage_num: int = 0
    coverage_den: int = 0
    unknown_num: int = 0
    durations: list[float] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)


def evaluate_case(ev: Evaluator, session: Session, case: GoldenCase, c: Cohort) -> None:
    trace = replay(session, case)
    hint = ev._hint(trace)
    c.cases += 1
    for claim in case.claims:
        c.gold_claims[claim.label] += 1

    # The reference answer as a whole: extraction, supported verdicts, grounding, CAI.
    result = ev.evaluate(trace)
    c.durations.append(result.duration_ms)
    c.cai.append(result.cai)
    for reason in result.na_reasons:
        c.na[reason] += 1
    c.coverage_num += result.counts["d_s"] + result.counts["d_c"]
    c.coverage_den += result.counts["n"]
    c.unknown_num += result.counts["u"]
    gold_spans = [cl.span for cl in case.claims if cl.label == "supported"]
    c.extracted += len(result.claims)
    c.extracted_matched += sum(any(overlaps(v.span, g) for g in gold_spans) for v in result.claims)
    for claim in (cl for cl in case.claims if cl.label == "supported"):
        mine = [v for v in result.claims if overlaps(v.span, claim.span)]
        c.gold_identified += bool(mine)
        c.gold_parsed += any(v.kind != "unparsed" for v in mine)
        predicted = combine(mine)
        c.confusion[("supported", predicted)] += 1
        if predicted != "supported":
            c.misses.append(f"{case.id} supported→{predicted}: {claim.text}")
        for v in mine:
            c.grounding[("grounded", v.grounding)] += 1

    # Contradicted and unknown claims, each as its own one-sentence answer, same evidence.
    for claim in (cl for cl in case.claims if cl.label != "supported"):
        verdicts = [
            ev.judge(x, Facts.from_evidence(trace), False) for x in ev.claims(claim.text, hint)
        ]
        predicted = combine(verdicts)
        c.confusion[(claim.label, predicted)] += 1
        if predicted != claim.label:
            c.misses.append(f"{case.id} {claim.label}→{predicted}: {claim.text}")
        if claim.label == "contradicted":
            # A contradicted sentence can split into a true part and a false part ("X evolves
            # into Y at level 22"): each atomic claim is expected grounded exactly when the
            # replayed evidence (independently read tool output) states it.
            for v in verdicts:
                expected = "grounded" if v.status == "supported" else "not_grounded"
                c.grounding[(expected, v.grounding)] += 1


# --- Adversarial perturbations ----------------------------------------------------------------


@dataclass
class Probe:
    family: str
    text: str
    expected: str  # supported / contradicted / not_supported (unknown or contradicted)


def probes(canon: Facts, step: int = 3) -> list[Probe]:
    """Perturbed claims with an unaltered twin each, built from canonical facts."""
    out: list[Probe] = []
    mons = sorted(canon.types)[::step]
    others = sorted(canon.types)
    stat_cycle = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
    for i, p in enumerate(mons):
        title = display(p)
        stats = canon.stats[p]
        stat = stat_cycle[i % 6]
        word = STAT_WORDS[stat]
        out.append(Probe("stat_value", f"{title} has a base {word} of {stats[stat]}.", "supported"))
        out.append(
            Probe(
                "stat_value",
                f"{title} has a base {word} of {stats[stat] + 7 + i % 11}.",
                "contradicted",
            )
        )
        other_stat = next((s for s in stat_cycle if stats[s] != stats[stat]), None)
        if other_stat:  # Ditto and Mew have one value in every stat: nothing to swap in
            out.append(
                Probe(
                    "swapped_value",
                    f"{title} has a base {word} of {stats[other_stat]}.",
                    "contradicted",
                )
            )
        types = "/".join(t.capitalize() for t in sorted(canon.types[p]))
        out.append(Probe("wrong_entity", f"{title} is {types}-type.", "supported"))
        q = next(
            o  # a Pokémon for which the claimed typing is really false
            for o in others[(i * 7) % len(others) :] + others
            if not canon.types[p] <= canon.types[o]
        )
        out.append(Probe("wrong_entity", f"{display(q)} is {types}-type.", "contradicted"))
        evo = next((t for (s, t) in canon.evolutions if s == p), None)
        if evo:
            out.append(
                Probe("false_relationship", f"{title} evolves into {display(evo)}.", "supported")
            )
            wrong = next(
                o
                for o in others[(i * 5) % len(others) :] + others
                if (p, o) not in canon.evolutions and o != p
            )
            out.append(
                Probe(
                    "false_relationship", f"{title} evolves into {display(wrong)}.", "contradicted"
                )
            )
        learnset = canon.learnsets.get(p, {})
        if learnset:
            known = sorted(learnset)[i % len(learnset)]
            out.append(
                Probe(
                    "learnset",
                    f"{title} can learn {display(known)} in Red/Blue/Yellow.",
                    "supported",
                )
            )
            unlearnable = next(
                (m for m in sorted(canon.moves)[i % 50 :] if m not in learnset), None
            )
            if unlearnable:
                out.append(
                    Probe(
                        "learnset",
                        f"{title} can learn {display(unlearnable)} in Red/Blue/Yellow.",
                        "contradicted",
                    )
                )
        out.append(
            Probe(
                "invented_move",
                f"{title} can learn Shadow Lasso in Red/Blue/Yellow.",
                "not_supported",
            )
        )
        abilities = canon.abilities.get(p, {})
        if abilities:
            mine = min(abilities)
            out.append(Probe("ability", f"{title} can have {display(mine)}.", "supported"))
            all_abilities = sorted({a for ab in canon.abilities.values() for a in ab})
            theirs = next(
                a
                for a in all_abilities[(i * 3) % len(all_abilities) :] + all_abilities
                if a not in abilities
            )
            out.append(Probe("ability", f"{title} can have {display(theirs)}.", "contradicted"))
        mults = {t: canon.multiplier(t, canon.types[p]) for t in sorted(canon.all_types)}
        weak = next((t for t, m in mults.items() if m == 2), None)
        if weak:
            out.append(
                Probe(
                    "matchup",
                    f"{title} takes 2× damage from {weak.capitalize()} moves.",
                    "supported",
                )
            )
            notweak = next(t for t, m in mults.items() if m != 2)
            out.append(
                Probe(
                    "matchup",
                    f"{title} takes 2× damage from {notweak.capitalize()} moves.",
                    "contradicted",
                )
            )
    return out


# Author-written phrasings, deliberately unlike the generator's templates. Labels are the
# author's from well-known facts, then confirmed against reference.db by the test suite.
PHRASINGS: list[Probe] = [
    Probe("phrasing", "Pikachu's base Speed is 90.", "supported"),
    Probe("phrasing", "Snorlax has 110 base Attack.", "supported"),
    Probe("phrasing", "Charizard's types are Fire and Flying.", "supported"),
    Probe("phrasing", "Gengar is a Ghost/Poison type.", "supported"),
    Probe("phrasing", "Bulbasaur evolves into Ivysaur at level 16.", "supported"),
    Probe("phrasing", "Eevee evolves into Vaporeon with a Water Stone.", "supported"),
    Probe("phrasing", "Alakazam is faster than Machamp.", "supported"),
    Probe("phrasing", "Electric has no effect on Ground.", "supported"),
    Probe("phrasing", "Gyarados takes 4× damage from Electric moves.", "supported"),
    Probe("phrasing", "Mew is a mythical Pokémon.", "supported"),
    Probe("phrasing", "Onix resists Fire moves.", "supported"),
    Probe("phrasing", "Pikachu's base Speed is 100.", "contradicted"),
    Probe("phrasing", "Charizard's types are Fire and Dragon.", "contradicted"),
    Probe("phrasing", "Bulbasaur evolves into Ivysaur at level 18.", "contradicted"),
    Probe("phrasing", "Machamp is faster than Alakazam.", "contradicted"),
    Probe("phrasing", "Gyarados takes 2× damage from Electric moves.", "contradicted"),
    Probe("phrasing", "Snorlax is a legendary Pokémon.", "contradicted"),
    Probe("phrasing", "Snorlax is the fan favourite of most trainers.", "not_supported"),
    Probe("phrasing", "With 110 Attack and huge HP, Snorlax is a tank.", "not_supported"),
    # In Red/Blue/Yellow, Charizard learns Flamethrower by level-up only (level 46), not by TM.
    Probe("phrasing", "Charizard learns Flamethrower by level-up.", "supported"),
    Probe("phrasing", "Charizard learns Flamethrower from a TM.", "contradicted"),
    # Pikachu learns Thunder both ways (level 41 and TM): either claim is true.
    Probe("phrasing", "Pikachu learns Thunder from a TM.", "supported"),
    Probe("phrasing", "Pikachu learns Thunder by level-up at level 41.", "supported"),
]


def run_probes(ev: Evaluator, items: list[Probe]) -> tuple[dict, list[str]]:
    empty = Facts(source="evidence")
    table: dict[str, Counter] = defaultdict(Counter)
    misses = []
    for probe in items:
        verdicts = [ev.judge(c, empty, False) for c in ev.claims(probe.text)]
        got = combine(verdicts)
        ok = got != "supported" if probe.expected == "not_supported" else got == probe.expected
        table[probe.family][(probe.expected, got)] += 1
        if not ok:
            misses.append(f"[{probe.family}] expected {probe.expected}, got {got}: {probe.text}")
    return table, misses


# --- Grounding controls -----------------------------------------------------------------------


# Answers written the way the chat model writes (Markdown, bullets, tables, lists), by the
# author. Every fact is meant to be true except where marked; this measures how much of such
# prose the extractor parses, not an independent accuracy figure.
STYLE_ANSWERS: list[tuple[str, str]] = [
    (
        "all true",
        "**Charizard** is a **Fire/Flying**-type Pokémon.\n\n- **HP:** 78\n- **Attack:** 84\n- **Speed:** 100\n\nIt's weak to **Rock** (4×), **Water** and **Electric** (2×).",
    ),
    (
        "all true",
        "Gengar (Ghost/Poison) has a base Special Attack of 130 and 110 Speed. It evolves from Haunter by trade.",
    ),
    (
        "all true",
        "Snorlax's base stats:\n\n| Stat | Value |\n|---|---|\n| HP | 160 |\n| Attack | 110 |\n| Speed | 30 |",
    ),
    (
        "all true",
        "Pikachu evolves into Raichu when exposed to a Thunder Stone. Before that, Pichu evolves into Pikachu through high friendship.",
    ),
    (
        "all true",
        "Eevee can evolve into Vaporeon (Water Stone), Jolteon (Thunder Stone) or Flareon (Fire Stone).",
    ),
    (
        "all true",
        "Yes: Electric moves are super effective against Water, so Pikachu has the edge over Squirtle.",
    ),
    ("all true", "Mewtwo is a legendary Pokémon with a base Special Attack of 154."),
    (
        "all true",
        "Machamp evolves from Machoke by trade, and Machoke evolves from Machop at level 28.",
    ),
    ("all true", "Onix (Rock/Ground) is weak to Water, Grass, Ice, Fighting and Ground."),
    ("one error: Alakazam's Speed is 120", "Alakazam is Psychic-type and has a base Speed of 150."),
]


def style_section(ev: Evaluator) -> list[str]:
    rows, totals = [], Counter()
    for note, answer in STYLE_ANSWERS:
        verdicts = [ev.judge(c, Facts(source="evidence"), False) for c in ev.claims(answer)]
        kinds = Counter(v.status for v in verdicts)
        parsed = sum(v.kind != "unparsed" for v in verdicts)
        totals.update(kinds)
        totals["parsed"] += parsed
        totals["claims"] += len(verdicts)
        first = answer.split("\n")[0][:60].replace("|", "/")
        rows.append(
            (
                first,
                note,
                len(verdicts),
                parsed,
                kinds["supported"],
                kinds["contradicted"],
                kinds["unknown"],
            )
        )
    return [
        "## Answers in the chat model's style (author-written)",
        "",
        (
            "Markdown, bullets, tables and lists, like the agent's real answers. Labels are the "
            "author's; this measures how much such prose the extractor parses and how it's judged. "
            "Unparsed sentences count as unknown claims; nothing is dropped."
        ),
        "",
        *table(
            [
                "Answer (start)",
                "Author's note",
                "Claims",
                "Parsed",
                "Supported",
                "Contradicted",
                "Unknown",
            ],
            rows,
        ),
        "",
        (
            f"Totals: {totals['claims']} claims, {pct(totals['parsed'], totals['claims'])} parsed; "
            f"{totals['supported']} supported, {totals['contradicted']} contradicted, {totals['unknown']} unknown."
        ),
        "",
    ]


def grounding_controls(
    ev: Evaluator, session: Session, cases: list[GoldenCase]
) -> dict[str, Counter]:
    """True-but-ungrounded (no tools at all) and grounded-but-false (tampered evidence)."""
    out: dict[str, Counter] = {"no_evidence": Counter(), "misleading_evidence": Counter()}
    for case in cases:
        if case.intent != "stats" or case.template != "base-stat":
            continue
        trace = replay(session, case)
        bare = trace.model_copy(update={"steps": [s for s in trace.steps if s.kind != "tool"]})
        for v in ev.evaluate(bare).claims:
            out["no_evidence"][(v.status, v.grounding)] += 1
        fact = case.required_facts[0]
        stat, true_value = fact.attribute, fact.value
        tampered = copy.deepcopy(trace)
        steps = []
        for s in tampered.steps:
            if (
                isinstance(s, ToolStep)
                and isinstance(s.result, dict)
                and isinstance(s.result.get("stats"), dict)
            ):
                s = s.model_copy(
                    update={
                        "result": {
                            **s.result,
                            "stats": {**s.result["stats"], stat: true_value + 21},
                        }
                    }
                )
            steps.append(s)
        tampered = tampered.model_copy(update={"steps": steps})
        answer = case.reference_answer.replace(f"of {true_value}.", f"of {true_value + 21}.")
        for v in ev.evaluate(tampered, answer=answer).claims:
            out["misleading_evidence"][(v.status, v.grounding)] += 1
    return out


# --- Report -----------------------------------------------------------------------------------


def pct(n: int, d: int) -> str:
    return "N/A (0)" if d == 0 else f"{n}/{d} ({100 * n / d:.1f}%)"


def class_metrics(confusion: Counter) -> list[tuple]:
    rows = []
    for label in LABELS:
        tp = confusion[(label, label)]
        predicted = sum(n for (_, p), n in confusion.items() if p == label)
        actual = sum(n for (lab, _), n in confusion.items() if lab == label)
        rows.append((label, pct(tp, predicted), pct(tp, actual)))
    return rows


def table(header: Iterable[str], rows: Iterable[Iterable]) -> list[str]:
    header = list(header)
    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *("| " + " | ".join(str(c) for c in r) + " |" for r in rows),
    ]


def cohort_section(c: Cohort) -> list[str]:
    conf = c.confusion
    total = sum(conf.values())
    correct = sum(conf[(lab, lab)] for lab in LABELS)
    contra_total = sum(n for (lab, _), n in conf.items() if lab == "contradicted")
    supported_total = sum(n for (lab, _), n in conf.items() if lab == "supported")
    false_alarms = conf[("supported", "contradicted")]
    g_correct = sum(n for (e, g), n in c.grounding.items() if e == g)
    g_total = sum(c.grounding.values())
    scored = [x for x in c.cai if x is not None]
    lines = [
        f"### {c.name}",
        "",
        (
            f"{c.cases} cases; annotated claims: {sum(c.gold_claims.values())} "
            f"({c.gold_claims['supported']} supported, {c.gold_claims['contradicted']} contradicted, "
            f"{c.gold_claims['unknown']} unknown)."
        ),
        "",
        *table(
            ["Measure", "Result"],
            [
                (
                    "Extraction precision (extracted claims matching an annotated claim)",
                    pct(c.extracted_matched, c.extracted),
                ),
                (
                    "Extraction recall, identified (any claim, incl. unparsed)",
                    pct(c.gold_identified, c.gold_claims["supported"]),
                ),
                (
                    "Extraction recall, parsed into a checkable claim",
                    pct(c.gold_parsed, c.gold_claims["supported"]),
                ),
                ("Canonical verdict accuracy (all labelled claims)", pct(correct, total)),
                (
                    "Contradiction detection recall",
                    pct(conf[("contradicted", "contradicted")], contra_total),
                ),
                (
                    "False alarms (supported claims called contradicted)",
                    pct(false_alarms, supported_total),
                ),
                ("Grounding classification accuracy", pct(g_correct, g_total)),
                (
                    "Verification coverage on reference answers (resolved / extracted)",
                    pct(c.coverage_num, c.coverage_den),
                ),
                ("Unknown rate on reference answers", pct(c.unknown_num, c.coverage_den)),
                ("Reference answers with a CAI", pct(len(scored), len(c.cai))),
                (
                    "CAI on reference answers: mean / min",
                    f"{statistics.mean(scored):.1f} / {min(scored):.1f}" if scored else "N/A",
                ),
            ],
        ),
        "",
        "Per-class precision / recall:",
        "",
        *table(["Class", "Precision", "Recall"], class_metrics(conf)),
        "",
        "Confusion (rows: label, columns: predicted):",
        "",
        *table(
            ["Label \\ predicted", *LABELS],
            [(lab, *(conf[(lab, p)] for p in LABELS)) for lab in LABELS],
        ),
        "",
    ]
    if c.na:
        lines += ["CAI N/A reasons: " + ", ".join(f"{k} {v}" for k, v in c.na.items()) + ".", ""]
    if c.misses:
        lines += ["Misclassified claims:", "", *(f"- {m}" for m in c.misses), ""]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    data = load()
    reviewed_ids = human_reviewed(data, load_ledger())
    started = time.perf_counter()
    with Session(get_engine()) as session:
        canon = Facts.from_reference(session)
        ev = Evaluator(canon)
        reviewed, generated = (
            Cohort("Owner-reviewed cases"),
            Cohort("Generated cases (code cross-checked only)"),
        )
        for case in data.cases:
            evaluate_case(ev, session, case, reviewed if case.id in reviewed_ids else generated)
        perturb, perturb_misses = run_probes(ev, probes(canon))
        phrase, phrase_misses = run_probes(ev, PHRASINGS)
        style = style_section(ev)
        controls = grounding_controls(ev, session, data.cases)
    elapsed = time.perf_counter() - started
    durations = reviewed.durations + generated.durations

    def probe_rows(t: dict[str, Counter]) -> list[tuple]:
        rows = []
        for family, conf in sorted(t.items()):
            contra = sum(n for (e, _), n in conf.items() if e == "contradicted")
            caught = conf[("contradicted", "contradicted")]
            twins = sum(n for (e, _), n in conf.items() if e == "supported")
            alarms = conf[("supported", "contradicted")]
            twin_ok = conf[("supported", "supported")]
            ns = sum(n for (e, _), n in conf.items() if e == "not_supported")
            ns_ok = sum(
                n for (e, g), n in conf.items() if e == "not_supported" and g != "supported"
            )
            ns_strict = conf[("not_supported", "contradicted")]
            rows.append(
                (
                    family,
                    pct(caught, contra),
                    pct(alarms, twins),
                    pct(twin_ok, twins),
                    f"{pct(ns_ok, ns)}, strict {pct(ns_strict, ns)}" if ns else "-",
                )
            )
        return rows

    all_pert = Counter()
    for conf in perturb.values():
        all_pert.update(conf)
    lines = [
        "# Deterministic evaluator validation",
        "",
        (
            f"Generated by `python -m tools.evaluator_validation` on {time.strftime('%Y-%m-%d')}. Golden dataset "
            f"`{data.dataset_id}` v{data.dataset_version}, reference data `{canon.version[:16]}` "
            f"(matches the dataset: {canon.version == data.source.reference_fingerprint}). Answers are the "
            "golden reference answers and labelled claim texts, replayed through the real agent loop and "
            "tools with a scripted model: no provider, no paid calls."
        ),
        "",
        (
            "**What these numbers can and can't say.** The golden answers come from the same sentence "
            "templates the extractor was written against, so extraction on them measures template "
            "coverage, not robustness to a real model's prose. The perturbation suite and the "
            "author-written phrasing set below probe beyond the templates; neither replaces live model "
            "answers, which need the owner's approval to generate."
        ),
        "",
        (
            "**How the extractor was developed (read before trusting the golden numbers).** The "
            "golden set was used as a development set: these failures were found by validation runs "
            "and fixed in general code, never with case-specific rules. (1) Possessive names "
            '("Arbok\'s") weren\'t recognised. (2) "Red/Blue/Yellow" was tagged as colours, '
            'breaking every learnset claim. (3) "Mime Jr." kept a stray full stop. (4) Learnsets '
            "kept one method per move, though 225 Pokémon-move pairs have two (level-up and TM). "
            "(5) A tie for a rank was called a contradiction. (6) Lines without final punctuation "
            "(bullets, table rows) were silently dropped, which shrinks N and could inflate "
            'accuracy. (7) A method in one clause leaked into the next ("…by trade, and Machoke '
            'evolves … at level 28"). Two labels in the harness were wrong, not the checker: a '
            '"wrong entity" probe that was actually true (Graveler is Ground-type), and the author\'s '
            "claim that Charizard learns Flamethrower from a TM (Gen 1: level-up only). Because of this "
            "tuning the golden figures are development results, not a held-out test; new, unseen "
            "answers (ideally real model output) are the next real test."
        ),
        "",
        "## Golden benchmark, by cohort",
        "",
        *cohort_section(reviewed),
        *cohort_section(generated),
        "## Adversarial perturbations",
        "",
        (
            "Built from canonical facts for every third Pokémon, each with an unaltered twin. "
            '"Caught" = called contradicted. Invented moves aren\'t in reference.db at all, so the '
            "right verdict is not-supported (unknown or contradicted); strict = contradicted."
        ),
        "",
        *table(
            [
                "Family",
                "Contradictions caught",
                "False alarms on twins",
                "Twins supported",
                "Not-supported (invented)",
            ],
            probe_rows(perturb),
        ),
        "",
        (
            f"All families: contradictions caught {pct(all_pert[('contradicted', 'contradicted')], sum(n for (e, _), n in all_pert.items() if e == 'contradicted'))}; "
            f"false alarms {pct(all_pert[('supported', 'contradicted')], sum(n for (e, _), n in all_pert.items() if e == 'supported'))}."
        ),
        "",
        *(
            ["Perturbation misses:", "", *(f"- {m}" for m in perturb_misses), ""]
            if perturb_misses
            else []
        ),
        "## Author-written phrasings (not independent labels)",
        "",
        *table(
            [
                "Family",
                "Contradictions caught",
                "False alarms",
                "Supported correctly",
                "Not-supported",
            ],
            probe_rows(phrase),
        ),
        "",
        *(
            ["Phrasing misses:", "", *(f"- {m}" for m in phrase_misses), ""]
            if phrase_misses
            else []
        ),
        *style,
        "## Grounding controls",
        "",
        (
            "No evidence: the stat cases' reference answers judged against a trace with every tool step "
            "removed (expected: supported, not grounded). Misleading evidence: the tool's stat tampered "
            "to a wrong value and the answer repeating it (expected: contradicted, grounded)."
        ),
        "",
        *table(
            ["Control", "Outcomes (canonical, grounding)"],
            [
                (k, ", ".join(f"{a}+{b}: {n}" for (a, b), n in sorted(v.items())))
                for k, v in controls.items()
            ],
        ),
        "",
        "## Performance",
        "",
        (
            f"Per reference answer: median {statistics.median(durations):.2f} ms, max {max(durations):.2f} ms "
            f"(extraction, canonical checks, grounding and scoring; replay excluded). Whole validation: {elapsed:.1f} s."
        ),
        "",
    ]
    report = "\n".join(lines)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8", newline="\n")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
