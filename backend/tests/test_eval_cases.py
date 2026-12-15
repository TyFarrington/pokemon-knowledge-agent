"""Keep the eval set well-formed (the cases themselves run against real data via evals.run)."""

import asyncio

import pytest

from app.agent.tools import TOOLS_BY_NAME
from evals.cases import CASES


def test_case_ids_are_unique() -> None:
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))


def test_cases_reference_real_tools_with_valid_args() -> None:
    for case in CASES:
        assert case.acceptable_tools <= TOOLS_BY_NAME.keys(), case.id
        TOOLS_BY_NAME[case.tool].args.model_validate(case.args)


def test_every_category_is_covered() -> None:
    categories = {c.category for c in CASES}
    assert {"lookup", "ranking", "evolution", "matchup", "graph", "out-of-scope"} <= categories


def test_conversation_cases_replay_earlier_lookups_and_catch_regressions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agent.loop import AgentEvent
    from evals import run
    from evals.cases import EvalCase

    seen: list[list] = []

    def scripted(*turn_events):
        turns = list(turn_events)

        async def agent(history, *_a, **_k):
            seen.append(list(history))
            for event in turns.pop(0):
                yield event

        return agent

    lookup = [
        AgentEvent(
            type="tool_result",
            data={"id": "c", "name": "get_pokemon", "ok": True, "entities": []},
            audit={"arguments": '{"pokemon": "gengar"}', "result": {"speed": 110}},
        ),
        AgentEvent(type="token", data={"text": "Gengar is fast."}),
    ]
    case = EvalCase(
        "t",
        "conversation",
        "What's its Speed?",
        "get_pokemon",
        {"pokemon": "gengar"},
        ("110",),
        turns=("Tell me about Gengar",),
        max_tool_calls=0,
    )
    monkeypatch.setattr(run.credentials, "call_kwargs", lambda *_a: {})

    monkeypatch.setattr(
        run, "run_agent", scripted(lookup, [AgentEvent(type="token", data={"text": "It's 110."})])
    )
    assert asyncio.run(run.check_agent(None, case, "fake/model")).passed  # type: ignore[arg-type]
    # The follow-up saw the first turn's lookup and its result, as the chat replays it.
    roles = [m.role for m in seen[1]]
    assert roles == ["user", "assistant", "tool", "assistant", "user"]
    assert seen[1][2].content == '{"speed":110}'

    # A repeated lookup and glued text both fail the follow-up.
    again = [*lookup[:1], AgentEvent(type="token", data={"text": "Checked.It's 110."})]
    monkeypatch.setattr(run, "run_agent", scripted(lookup, again))
    outcome = asyncio.run(run.check_agent(None, case, "fake/model"))  # type: ignore[arg-type]
    assert not outcome.passed
    assert "1 tool calls, max 0" in outcome.detail and "run-together" in outcome.detail
    assert "repeated an earlier lookup: ['get_pokemon']" in outcome.detail
