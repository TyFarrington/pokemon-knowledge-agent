"""Smoke tests for the capture-budget benchmark (tools/trace_budget_benchmark.py), on the seeded
test database. The benchmark itself runs against the real reference.db; these check that its
replay and measurement helpers do what the report says."""

import asyncio

from sqlalchemy.orm import Session

from app.evaluator.trace import TraceLimits
from tools.trace_budget_benchmark import PROFILES, Turn, found_facts, mentions, run_turn

PIKACHU = Turn(
    id="t:pikachu",
    kind="golden",
    question="What type is Pikachu?",
    rounds=[[("get_pokemon", {"pokemon": "pikachu"})]],
    answer="Pikachu is Electric-type.",
    facts=[("f1", ["electric"]), ("f2", 90), ("f3", {"skip": True})],
)


def test_profiles_are_the_four_agreed_configurations() -> None:
    assert [(p.tool_result_bytes, p.turn_evidence_bytes) for p in PROFILES] == [
        (256_000, 1_000_000),
        (524_288, 1_000_000),
        (256_000, 5_242_880),
        (524_288, 5_242_880),
    ]


def test_replay_is_identical_across_profiles_and_off(session: Session) -> None:
    traces = [asyncio.run(run_turn(session, PIKACHU, p)) for p in PROFILES]
    assert all(t is not None and t.complete and t.answer == PIKACHU.answer for t in traces)
    assert len({tuple(s.kind for s in t.steps) for t in traces}) == 1
    assert asyncio.run(run_turn(session, PIKACHU, None)) is None  # evaluator off: no trace


def test_facts_are_found_in_kept_evidence_and_lost_when_cut(session: Session) -> None:
    kept = asyncio.run(run_turn(session, PIKACHU, PROFILES[0]))
    assert found_facts(PIKACHU, kept) == {"f1", "f2"}  # the dict fact can't be text-matched
    cut = asyncio.run(run_turn(session, PIKACHU, TraceLimits(tool_result_bytes=1_000)))
    assert cut.steps[1].result_cut_reason == "tool_cap" and found_facts(PIKACHU, cut) == set()


def test_cancelled_replay_is_recorded_as_cancelled(session: Session) -> None:
    trace = asyncio.run(run_turn(session, PIKACHU, PROFILES[0], cancel_after="tool_call"))
    assert trace.outcome == "cancelled" and not trace.complete


def test_number_matching_does_not_match_inside_other_numbers() -> None:
    assert mentions('{"speed": 90}', 90) and not mentions('{"speed": 190}', 90)
    assert mentions("[2.0]", 2.0) and mentions('"electric"', ["electric"])
    assert mentions("x", True) is None and mentions("x", {"a": 1}) is None
