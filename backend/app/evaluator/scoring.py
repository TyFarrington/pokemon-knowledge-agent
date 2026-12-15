"""Pure scoring functions (layer L7): counts in, metrics and CAI-v1 out.

Everything is computed from integer counts, never from rounded percentages. A metric whose
denominator is zero is None (shown as N/A), never 0 or 100. CAI-v1 is a product-defined,
verification-adjusted index, not a probability that an answer is correct.

Notation (metric dictionary, section B): N claims = D_S + D_C + M_S + M_C + U + A, where D_* are
deterministic verdicts, M_* local-semantic verdicts (0 until then), U unknown and A
abstained or check errors. G counts claims grounded in evidence returned during the turn.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from typing import Literal

METRIC_DEFINITION_VERSION = "metric-dictionary-2026-11-13"
SCORE_FORMULA_VERSION = "cai-v1"
CAI_WEIGHTS = (0.70, 0.20, 0.10)  # base correctness, grounding, verification coverage

NaReason = Literal[
    "trace_incomplete",
    "not_answered",
    "no_factual_claims",
    "canonical_version_missing",
    "grounding_unassessable",
]


@dataclass(frozen=True)
class Counts:
    """Raw integer counters for one response, or a summed cohort of compatible responses."""

    n: int = 0  # extracted factual claims
    d_s: int = 0  # deterministically supported
    d_c: int = 0  # deterministically contradicted
    m_s: int = 0  # semantically supported
    m_c: int = 0  # semantically contradicted
    u: int = 0  # unknown / insufficient evidence (includes unparsed claims)
    a: int = 0  # abstained or check error
    g: int = 0  # grounded in this turn's tool evidence
    g_assessed: int = 0  # claims whose grounding could be decided (grounded or not)
    true_ungrounded: int = 0  # canonically supported, not grounded (self-knowledge)
    false_grounded: int = 0  # canonically contradicted, yet grounded (faulty evidence)
    unparsed: int = 0  # factual-looking sentences no rule could parse (a subset of u)

    def __post_init__(self) -> None:
        if self.n != self.d_s + self.d_c + self.m_s + self.m_c + self.u + self.a:
            raise ValueError("counts don't add up: N must equal D_S+D_C+M_S+M_C+U+A")
        if not 0 <= self.g <= self.g_assessed <= self.n:
            raise ValueError("grounding counts out of range")

    @property
    def s(self) -> int:  # canonically supported
        return self.d_s + self.m_s

    @property
    def r(self) -> int:  # canonically resolved
        return self.d_s + self.d_c + self.m_s + self.m_c

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(
            **{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)}
        )


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int

    @property
    def value(self) -> float | None:
        return None if self.denominator == 0 else self.numerator / self.denominator


def counts_from_verdicts(
    verdicts: Iterable[tuple[str, str, Literal["grounded", "not_grounded", "unassessable"], bool]],
) -> Counts:
    """From per-claim (canonical status, method, grounding, unparsed) tuples.

    status: supported / contradicted / unknown / abstained; method: deterministic or
    local_semantic. Unknown claims stay unknown whatever their grounding."""
    c = dict.fromkeys((f.name for f in fields(Counts)), 0)
    for status, method, grounding, unparsed in verdicts:
        c["n"] += 1
        semantic = method == "local_semantic"
        if status == "supported":
            c["m_s" if semantic else "d_s"] += 1
        elif status == "contradicted":
            c["m_c" if semantic else "d_c"] += 1
        elif status == "abstained":
            c["a"] += 1
        else:
            c["u"] += 1
        c["unparsed"] += unparsed
        if grounding != "unassessable":
            c["g_assessed"] += 1
        if grounding == "grounded":
            c["g"] += 1
            c["false_grounded"] += status == "contradicted"
        elif status == "supported":
            c["true_ungrounded"] += 1
    return Counts(**c)


def metric_values(c: Counts) -> dict[str, Ratio]:
    """Every metric as numerator/denominator (value None when the denominator is 0)."""
    return {
        "exact_correctness": Ratio(c.d_s, c.d_s + c.d_c),
        "adjudicated_correctness": Ratio(c.d_s + c.m_s, c.r),
        "contradiction_rate": Ratio(c.d_c + c.m_c, c.n),
        "exact_contradiction_rate": Ratio(c.d_c, c.n),
        "verification_coverage": Ratio(c.r, c.n),
        "exact_coverage": Ratio(c.d_s + c.d_c, c.n),
        "unknown_rate": Ratio(c.u, c.n),
        "abstain_rate": Ratio(c.a, c.n),
        "grounding_rate": Ratio(c.g, c.n),
        "grounding_assessment_coverage": Ratio(c.g_assessed, c.n),
        "correct_but_ungrounded": Ratio(c.true_ungrounded, c.n),
        "grounded_but_false": Ratio(c.false_grounded, c.n),
    }


def required_fact_recall(matched: int, total: int) -> Ratio:
    """Offline only: required reference facts the answer stated correctly / all required."""
    return Ratio(matched, total)


@dataclass(frozen=True)
class CaiResult:
    value: float | None  # 0-100, unrounded; display rounds to 1 decimal
    na_reasons: tuple[NaReason, ...]
    formula_version: str = SCORE_FORMULA_VERSION


def na_reasons(
    c: Counts, *, trace_complete: bool, answered: bool, canonical_version: str | None
) -> tuple[NaReason, ...]:
    reasons: list[NaReason] = []
    if not answered:
        reasons.append("not_answered")
    if not trace_complete:
        reasons.append("trace_incomplete")
    if c.n == 0:
        reasons.append("no_factual_claims")
    if not canonical_version:
        reasons.append("canonical_version_missing")
    if c.g_assessed < c.n:
        reasons.append("grounding_unassessable")
    return tuple(reasons)


def compute_cai_v1(c: Counts, reasons: tuple[NaReason, ...] = ()) -> CaiResult:
    """CAI = 100 × C × (0.70 + 0.20·g + 0.10·v), with C = S/N, g = G/N, v = R/N.
    Any no-score reason, or N = 0, gives None: never a substitute zero, never re-weighted."""
    if reasons or c.n == 0:
        return CaiResult(None, reasons or ("no_factual_claims",))
    base, w_g, w_v = CAI_WEIGHTS
    value = 100 * (c.s / c.n) * (base + w_g * c.g / c.n + w_v * c.r / c.n)
    return CaiResult(min(100.0, max(0.0, value)), ())


@dataclass(frozen=True)
class Scored:
    """One response's counts with what makes it comparable to others."""

    counts: Counts
    eligible: bool  # passed every CAI gate
    cohort_key: tuple[str, ...]  # (metric def, formula, canonical data, extractor, checker)


@dataclass(frozen=True)
class CohortResult:
    counts: Counts
    cai: CaiResult
    responses: int
    excluded: int  # ineligible responses left out of the sums (always reported)


def aggregate_cohort_counts(results: Iterable[Scored]) -> CohortResult:
    """Sum the integer counts of eligible, version-compatible responses, then apply the formula
    once. Never the mean of per-response scores (claim counts differ). Mixed versions raise."""
    total, keys, used, excluded = Counts(), set(), 0, 0
    for r in results:
        keys.add(r.cohort_key)
        if len(keys) > 1:
            raise ValueError("incompatible cohort: results come from different versions")
        if not r.eligible:
            excluded += 1
            continue
        total, used = total + r.counts, used + 1
    cai = compute_cai_v1(total) if used else CaiResult(None, ("no_factual_claims",))
    return CohortResult(total, cai, used, excluded)


def as_dict(c: Counts) -> dict[str, int]:
    return asdict(c)
