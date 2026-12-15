"""Static contract checks on the offline golden benchmark.

These are code and data contract tests: they pass or fail, and say nothing about how accurate any
model is. They read only the committed dataset file (and, for replay, the small seeded test
database), never backend/.data. Whether the file still matches reference.db is checked by
`python -m evals.golden.generate --check`, and the facts by `python -m evals.golden.replay`.
"""

import re
from collections import Counter, defaultdict

import pytest
from sqlalchemy.orm import Session

from app.agent.tools import TOOLS_BY_NAME
from evals.cases import CASES
from evals.golden.replay import check_evidence, load, replay
from evals.golden.schema import Fact, GoldenCase, ReplayCall

DATA = load()
CLAIMS = [c for case in DATA.cases for c in case.claims]


def test_size_and_label_coverage_meet_the_spec() -> None:
    assert len(DATA.cases) >= 100
    assert len(CLAIMS) >= 300
    labels = Counter(c.label for c in CLAIMS)
    assert all(labels[label] >= 100 for label in ("supported", "contradicted", "unknown")), labels
    for case in DATA.cases:
        mine = {c.label for c in case.claims}
        assert mine == {"supported", "contradicted", "unknown"}, case.id


def test_versions_and_source_are_recorded() -> None:
    assert DATA.dataset_id == "golden-v1" and DATA.dataset_version >= 1
    assert DATA.review_status == "generated-unreviewed"  # never presented as human-labelled
    assert re.fullmatch(r"[0-9a-f]{64}", DATA.source.reference_fingerprint)
    assert DATA.source.tables["pokemon"] == 188 and DATA.source.scope


def test_ids_are_unique_and_questions_are_not_repeated() -> None:
    assert len({c.id for c in DATA.cases}) == len(DATA.cases)
    assert len({c.id for c in CLAIMS}) == len(CLAIMS)
    asked = Counter(
        (tuple(t.lower() for t in c.turns), c.question.strip().lower()) for c in DATA.cases
    )
    assert not [q for q, n in asked.items() if n > 1]


def test_no_pokemon_appears_in_both_splits() -> None:
    splits: dict[str, set[str]] = defaultdict(set)
    for case in DATA.cases:
        for subject in case.subjects:
            if subject.startswith("pokemon:"):
                splits[subject].add(case.split)
    leaked = [s for s, where in splits.items() if len(where) > 1]
    assert not leaked, leaked


def test_every_intent_is_in_both_splits() -> None:
    by_intent: dict[str, set[str]] = defaultdict(set)
    for case in DATA.cases:
        by_intent[case.intent].add(case.split)
    assert all(s == {"calibration", "heldout"} for s in by_intent.values()), by_intent


def test_reference_answers_are_exactly_their_supported_claims() -> None:
    for case in DATA.cases:
        supported = [c for c in case.claims if c.label == "supported"]
        assert " ".join(c.text for c in supported) == case.reference_answer, case.id
        for claim in supported:
            assert claim.span is not None
            assert case.reference_answer[claim.span[0] : claim.span[1]] == claim.text
        for claim in case.claims:
            if claim.label != "supported":
                assert claim.span is None and claim.text not in case.reference_answer


def test_claims_point_at_real_facts_and_say_how_they_differ() -> None:
    for case in DATA.cases:
        facts = {f.id for f in case.required_facts}
        assert facts, case.id
        for claim in case.claims:
            if claim.label == "unknown":
                assert claim.reason and not claim.fact_ids and claim.perturbation is None
                continue
            assert claim.fact_ids and set(claim.fact_ids) <= facts, claim.id
            if claim.label == "contradicted":
                p = claim.perturbation
                assert p is not None and p.true_value != p.claimed_value, claim.id
            else:
                assert claim.perturbation is None


def test_replay_calls_are_valid_tool_calls() -> None:
    for case in DATA.cases:
        assert case.replay_calls and set(case.acceptable_tools) <= set(TOOLS_BY_NAME)
        for call in case.replay_calls:
            assert call.tool in case.acceptable_tools, case.id
            TOOLS_BY_NAME[call.tool].args.model_validate(call.arguments)


def test_out_of_scope_cases_expect_a_decline() -> None:
    oos = [c for c in DATA.cases if c.intent == "out-of-scope"]
    assert oos and all(c.expect_decline for c in oos)
    assert not any(c.expect_decline for c in DATA.cases if c.intent != "out-of-scope")


def test_the_46_routing_cases_are_kept_separately() -> None:
    assert len(CASES) == 46
    assert not {c.id for c in CASES} & {c.id for c in DATA.cases}


def test_replay_runs_the_real_loop_with_no_provider(session: Session) -> None:
    """On the seeded test database: real tools, scripted answer, an offline trace."""
    case = GoldenCase(
        id="t001-lookup",
        intent="lookup",
        template="types",
        question="What type is Pikachu?",
        subjects=["pokemon:25"],
        split="calibration",
        required_facts=[
            Fact(id="t/f1", subject="pokemon:25", attribute="types", value=["electric"], source="t")
        ],
        claims=[],
        reference_answer="Pikachu is Electric-type.",
        acceptable_tools=["get_pokemon"],
        replay_calls=[ReplayCall(tool="get_pokemon", arguments={"pokemon": "pikachu"})],
    )
    trace = replay(session, case, run_id="test-run")
    assert trace.complete and trace.answer == "Pikachu is Electric-type."
    assert trace.ref.mode == "offline" and trace.ref.case_id == "t001-lookup"
    assert trace.ref.run_id == "test-run" and trace.provider == "replay"
    assert [s.kind for s in trace.steps] == ["model", "tool", "model"]
    check = check_evidence(case, trace)
    assert (check.found, check.checkable, check.missing) == (1, 1, [])


def test_evidence_check_reports_what_the_tools_did_not_return(session: Session) -> None:
    case = GoldenCase(
        id="t002-lookup",
        intent="lookup",
        template="types",
        question="What type is Pikachu?",
        subjects=["pokemon:25"],
        split="calibration",
        required_facts=[
            Fact(id="t/f1", subject="pokemon:25", attribute="types", value=["water"], source="t")
        ],
        claims=[],
        reference_answer="Pikachu is Water-type.",
        acceptable_tools=["get_pokemon"],
        replay_calls=[ReplayCall(tool="get_pokemon", arguments={"pokemon": "pikachu"})],
    )
    check = check_evidence(case, replay(session, case))
    assert check.found == 0 and check.missing == ["pokemon:25 types=['water']"]


@pytest.mark.parametrize("intent", sorted({c.intent for c in DATA.cases}))
def test_each_intent_has_a_case(intent: str) -> None:
    assert any(c.intent == intent for c in DATA.cases)


# --- Human review: a separate ledger, never inferred from the generated labels ------------------


def test_review_pack_covers_every_intent_and_the_boundary_cases() -> None:
    from evals.golden.review import choose, tags

    chosen = choose(DATA)
    by_intent = Counter(c.intent for c in chosen)
    assert len(chosen) == 42 and set(by_intent.values()) == {3} and len(by_intent) == 14
    covered = set().union(*(tags(c) for c in chosen))
    assert {
        "4x-weakness",
        "immunity",
        "resisted",
        "neutral",
        "dual-type",
        "hidden-ability",
        "item-evolution",
        "level-evolution",
        "cannot-learn",
        "multi-turn",
        "close-comparison",
    } <= covered


def test_ledger_is_tied_to_this_exact_dataset_and_data() -> None:
    from evals.golden.review import human_reviewed, load_ledger

    ledger = load_ledger()
    assert ledger.dataset_id == DATA.dataset_id
    assert ledger.reference_fingerprint == DATA.source.reference_fingerprint
    assert {r.case_id for r in ledger.reviews} <= {c.id for c in DATA.cases}
    # Reviewing a subset never relabels the rest: the dataset itself stays generated.
    assert DATA.review_status == "generated-unreviewed"
    assert human_reviewed(DATA, ledger) == {
        r.case_id for r in ledger.reviews if r.verdict == "approved"
    }


def test_reviews_made_on_other_data_do_not_count() -> None:
    from datetime import date

    from evals.golden.review import HumanReview, ReviewLedger, case_content_hash, human_reviewed

    case = DATA.cases[0]
    review = HumanReview(
        case_id=case.id,
        case_hash=case_content_hash(case),
        reviewer="owner",
        reviewed_at=date(2026, 11, 13),
        verdict="approved",
    )
    same = ReviewLedger(
        dataset_id=DATA.dataset_id,
        dataset_version=DATA.dataset_version,
        reference_fingerprint=DATA.source.reference_fingerprint,
        reviews=[review],
    )
    assert human_reviewed(DATA, same) == {case.id}
    stale_data = same.model_copy(update={"reference_fingerprint": "0" * 64})
    assert human_reviewed(DATA, stale_data) == set()
    rejected = same.model_copy(
        update={"reviews": [review.model_copy(update={"verdict": "rejected"})]}
    )
    assert human_reviewed(DATA, rejected) == set()


def test_an_edited_case_loses_its_approval() -> None:
    """Same dataset version and data, but the case content changed after the review."""
    from datetime import date

    from evals.golden.review import HumanReview, ReviewLedger, case_content_hash, human_reviewed

    case = DATA.cases[0]
    review = HumanReview(
        case_id=case.id,
        case_hash=case_content_hash(case),
        reviewer="owner",
        reviewed_at=date(2026, 11, 13),
        verdict="approved",
    )
    ledger = ReviewLedger(
        dataset_id=DATA.dataset_id,
        dataset_version=DATA.dataset_version,
        reference_fingerprint=DATA.source.reference_fingerprint,
        reviews=[review],
    )
    edited = DATA.model_copy(
        update={"cases": [case.model_copy(update={"question": "Changed?"}), *DATA.cases[1:]]}
    )
    assert human_reviewed(edited, ledger) == set()


def test_a_later_rejection_revokes_an_earlier_approval() -> None:
    from datetime import date

    from evals.golden.review import HumanReview, ReviewLedger, case_content_hash, human_reviewed

    case = DATA.cases[0]
    base = {"case_id": case.id, "case_hash": case_content_hash(case), "reviewer": "owner"}
    approve = HumanReview(**base, reviewed_at=date(2026, 11, 13), verdict="approved")
    reject = HumanReview(**base, reviewed_at=date(2026, 11, 14), verdict="rejected")
    ledger = ReviewLedger(
        dataset_id=DATA.dataset_id,
        dataset_version=DATA.dataset_version,
        reference_fingerprint=DATA.source.reference_fingerprint,
    )
    # Order in the file doesn't matter when dates differ: the later verdict wins.
    for reviews in ([approve, reject], [reject, approve]):
        assert human_reviewed(DATA, ledger.model_copy(update={"reviews": reviews})) == set()
    reapprove = HumanReview(**base, reviewed_at=date(2026, 11, 15), verdict="approved")
    assert human_reviewed(
        DATA, ledger.model_copy(update={"reviews": [approve, reject, reapprove]})
    ) == {case.id}


def test_the_owner_reviewed_exactly_the_review_pack() -> None:
    """2026-11-14: the owner approved all 42 pack cases. Only those count as human-reviewed;
    the other cases stay generated, and the dataset as a whole is still generated-unreviewed."""
    from evals.golden.review import choose, human_reviewed, load_ledger

    reviewed = human_reviewed(DATA, load_ledger())
    assert reviewed == {c.id for c in choose(DATA)} and len(reviewed) == 42
    assert len(DATA.cases) - len(reviewed) == 83
    assert DATA.review_status == "generated-unreviewed"
