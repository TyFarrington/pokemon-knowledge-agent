"""the pure scoring contract (metric dictionary section B, CAI-v1 in section F)."""

import pytest

from app.evaluator.scoring import (
    SCORE_FORMULA_VERSION,
    Counts,
    Scored,
    aggregate_cohort_counts,
    compute_cai_v1,
    counts_from_verdicts,
    metric_values,
    na_reasons,
    required_fact_recall,
)

KEY = ("metric-dictionary-2026-11-13", "cai-v1", "data-v1", "deterministic:v1")


def counts(**kw: int) -> Counts:
    assessed = kw.pop("g_assessed", None)
    base = {"d_s": 0, "d_c": 0, "u": 0, "a": 0, "g": 0, **kw}
    n = base["d_s"] + base["d_c"] + base["u"] + base["a"]
    return Counts(n=n, g_assessed=n if assessed is None else assessed, **base)


def test_the_specs_worked_example_scores_65_8() -> None:
    """N=10, D_S=7, D_C=1, U=2, G=8: C=.7, g=.8, v=.8 -> 100×.7×(.70+.16+.08) = 65.8."""
    c = counts(d_s=7, d_c=1, u=2, g=8)
    cai = compute_cai_v1(c)
    assert (
        cai.value == pytest.approx(65.8)
        and cai.formula_version == SCORE_FORMULA_VERSION == "cai-v1"
    )
    m = metric_values(c)
    assert m["exact_correctness"].value == pytest.approx(0.875)  # 7/8
    assert m["contradiction_rate"].value == pytest.approx(0.10)  # 1/10
    assert m["verification_coverage"].value == pytest.approx(0.80)  # 8/10
    assert (m["exact_correctness"].numerator, m["exact_correctness"].denominator) == (7, 8)


def test_no_factual_claims_is_na_never_zero_or_hundred() -> None:
    c = counts()
    assert compute_cai_v1(c).value is None and "no_factual_claims" in compute_cai_v1(c).na_reasons
    assert all(r.value is None for r in metric_values(c).values())


def test_zero_supported_claims_cannot_score_above_zero() -> None:
    assert compute_cai_v1(counts(d_c=3, g=3)).value == 0.0
    assert compute_cai_v1(counts(u=4, g=4)).value == 0.0


def test_every_gate_makes_cai_na_without_renormalising() -> None:
    c = counts(d_s=5, g=5)
    for kwargs, reason in [
        ({"trace_complete": False, "answered": True, "canonical_version": "v"}, "trace_incomplete"),
        ({"trace_complete": True, "answered": False, "canonical_version": "v"}, "not_answered"),
        (
            {"trace_complete": True, "answered": True, "canonical_version": None},
            "canonical_version_missing",
        ),
    ]:
        reasons = na_reasons(c, **kwargs)
        assert reason in reasons and compute_cai_v1(c, reasons).value is None
    unassessable = counts(d_s=5, g=4, g_assessed=4)  # one claim's grounding couldn't be decided
    reasons = na_reasons(unassessable, trace_complete=True, answered=True, canonical_version="v")
    assert reasons == ("grounding_unassessable",)


def test_counts_must_add_up() -> None:
    with pytest.raises(ValueError):
        Counts(n=3, d_s=1)
    with pytest.raises(ValueError):
        Counts(n=1, d_s=1, g=2, g_assessed=1)


def test_counts_from_verdicts_keeps_truth_and_grounding_apart() -> None:
    c = counts_from_verdicts(
        [
            ("supported", "deterministic", "grounded", False),
            ("supported", "deterministic", "not_grounded", False),  # true but ungrounded
            ("contradicted", "deterministic", "grounded", False),  # grounded in faulty evidence
            ("unknown", "deterministic", "not_grounded", True),  # unparsed
            ("abstained", "deterministic", "unassessable", False),
            ("supported", "local_semantic", "grounded", False),  # path
        ]
    )
    assert (c.n, c.d_s, c.d_c, c.u, c.a, c.m_s) == (6, 2, 1, 1, 1, 1)
    assert (c.g, c.g_assessed, c.true_ungrounded, c.false_grounded, c.unparsed) == (3, 5, 1, 1, 1)
    assert c.s == 3 and c.r == 4


def test_cohort_cai_sums_counts_first_and_differs_from_the_mean() -> None:
    """Uneven claim counts: the cohort score is not the average of response scores."""
    big = counts(d_s=9, d_c=1, g=10)  # 10 claims
    small = counts(d_c=1, g=1)  # 1 claim, CAI 0
    per_response = [compute_cai_v1(big).value, compute_cai_v1(small).value]
    cohort = aggregate_cohort_counts([Scored(big, True, KEY), Scored(small, True, KEY)])
    assert cohort.counts.n == 11 and cohort.counts.d_s == 9
    expected = 100 * (9 / 11) * (0.70 + 0.20 * 11 / 11 + 0.10 * 11 / 11)
    assert cohort.cai.value == pytest.approx(expected)
    assert cohort.cai.value != pytest.approx(sum(per_response) / 2)


def test_cohort_excludes_ineligible_responses_but_reports_them() -> None:
    cohort = aggregate_cohort_counts(
        [Scored(counts(d_s=2, g=2), True, KEY), Scored(counts(d_s=5, g=5), False, KEY)]
    )
    assert (cohort.responses, cohort.excluded, cohort.counts.n) == (1, 1, 2)


def test_mixed_versions_cannot_be_aggregated() -> None:
    other = (*KEY[:2], "data-v2", KEY[3])
    with pytest.raises(ValueError, match="incompatible"):
        aggregate_cohort_counts(
            [Scored(counts(d_s=1, g=1), True, KEY), Scored(counts(d_s=1, g=1), True, other)]
        )


def test_empty_cohort_is_na() -> None:
    assert aggregate_cohort_counts([]).cai.value is None


def test_required_fact_recall_is_a_plain_ratio() -> None:
    assert required_fact_recall(3, 4).value == 0.75 and required_fact_recall(0, 0).value is None
