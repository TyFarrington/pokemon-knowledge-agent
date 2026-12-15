"""the evaluator trace the agent loop emits. A scripted fake model only: no API key,
no network, no paid provider. The matrix follows the metric dictionary's criteria."""

import asyncio
import json
import logging
import time
from types import SimpleNamespace as NS
from typing import Any

import litellm
import pytest
from sqlalchemy.orm import Session

from app.agent.loop import AgentEvent, ChatMessage, run_agent
from app.evaluator import trace as trace_module
from app.evaluator.trace import (
    BoundedSink,
    EvalTrace,
    ListSink,
    NoopSink,
    TraceLimits,
    TraceRef,
)
from tests.test_agent_loop import FakeModel, _text, _tool

SECRET = "sk-test-DO-NOT-LEAK-1234"


def _collect(
    session: Session, fake: Any, sink: Any = None, steps: int = 4, **kw: Any
) -> list[AgentEvent]:
    async def go() -> list[AgentEvent]:
        history = [ChatMessage(role="user", content="Tell me about Pikachu")]
        return [
            e async for e in run_agent(history, session, "fake/model", steps, fake, sink=sink, **kw)
        ]

    return asyncio.run(go())


def _shape(events: list[AgentEvent]) -> list[tuple[str, dict]]:
    """What the chat sees (`audit` carries timings, which differ run to run)."""
    return [(e.type, e.data) for e in events]


def _pikachu() -> FakeModel:
    return FakeModel(
        [_tool(0, "call_1", "get_pokemon", '{"pokemon": "pikachu"}')],
        [_text("Pikachu is "), _text("Electric.")],
    )


def test_answered_turn_is_a_complete_correlated_trace(session: Session) -> None:
    sink = ListSink()
    ref = TraceRef(mode="offline", run_id="run-1", case_id="structured-pikachu")
    _collect(session, _pikachu(), sink, ref=ref)

    [trace] = sink.traces
    assert trace.schema_version == 2 and trace.ref == ref
    assert (trace.provider, trace.model, trace.outcome) == ("fake", "fake/model", "answered")
    assert trace.complete and not trace.truncated and trace.ended_at is not None
    assert trace.answer == "Pikachu is Electric."
    model0, tool, model1 = trace.steps
    assert (model0.kind, model0.step_id, model0.round, model0.finish) == (
        "model",
        0,
        0,
        "tool_calls",
    )
    assert (tool.kind, tool.step_id, tool.parent_step_id, tool.tool_call_id) == (
        "tool",
        1,
        0,
        "call_1",
    )
    assert (tool.name, tool.capability, tool.ok, tool.entities) == (
        "get_pokemon",
        "structured",
        True,
        ["pokemon:25"],
    )
    assert tool.result["name"] == "pikachu" and not tool.result_truncated
    assert (model1.step_id, model1.round, model1.finish) == (2, 1, "answer")


def test_usage_unavailable_stays_none_never_estimated(session: Session) -> None:
    sink = ListSink()
    _collect(session, _pikachu(), sink)
    for step in sink.traces[0].steps:
        if step.kind == "model":
            assert (
                step.input_tokens is None
                and step.output_tokens is None
                and step.response_id is None
            )


def test_provider_usage_and_response_id_when_reported(session: Session) -> None:
    final = NS(id="resp_42", choices=[], usage=NS(prompt_tokens=120, completion_tokens=7))
    first = NS(id="resp_42", choices=[NS(delta=NS(content="Hi.", tool_calls=None))], usage=None)
    sink = ListSink()
    _collect(session, FakeModel([first, final]), sink)
    [step] = sink.traces[0].steps
    assert (step.response_id, step.input_tokens, step.output_tokens) == ("resp_42", 120, 7)


def test_provider_error_is_sanitized(session: Session) -> None:
    async def failing(**_: Any):
        raise litellm.exceptions.AuthenticationError(
            message=f"invalid key {SECRET}", llm_provider="anthropic", model="claude"
        )

    sink = ListSink()
    events = _collect(session, failing, sink, llm_kwargs={"api_key": SECRET})
    assert [e.type for e in events] == ["error"]
    [trace] = sink.traces
    assert trace.outcome == "error" and not trace.complete
    assert trace.steps[0].finish == "error" and trace.steps[0].error == "AuthenticationError"
    assert SECRET not in trace.model_dump_json()


def test_tool_error_is_recorded_and_the_turn_still_answers(session: Session) -> None:
    fake = FakeModel(
        [_tool(0, "c1", "get_pokemon", '{"pokemon": "missingno"}')],
        [_text("Not in the knowledge base.")],
    )
    sink = ListSink()
    _collect(session, fake, sink)
    tool = sink.traces[0].steps[1]
    assert tool.kind == "tool" and tool.ok is False and sink.traces[0].outcome == "answered"


def test_unknown_tool_has_no_capability(session: Session) -> None:
    fake = FakeModel([_tool(0, "c1", "made_up_tool", "{}")], [_text("Sorry.")])
    sink = ListSink()
    _collect(session, fake, sink)
    tool = sink.traces[0].steps[1]
    assert (tool.name, tool.capability, tool.ok) == ("made_up_tool", None, False)


def test_step_limit_outcome(session: Session) -> None:
    loop_step = [_tool(0, "c", "count_by_type", "{}")]
    sink = ListSink()
    _collect(session, FakeModel(loop_step, loop_step), sink, steps=2)
    [trace] = sink.traces
    assert trace.outcome == "step_limit" and not trace.complete
    assert [s.kind for s in trace.steps] == ["model", "tool", "model", "tool"]


def test_multiple_tools_in_one_round_share_their_parent(session: Session) -> None:
    fake = FakeModel(
        [
            _tool(0, "a", "get_pokemon", '{"pokemon": "pikachu"}'),
            _tool(1, "b", "get_pokemon", '{"pokemon": "raichu"}'),
        ],
        [_text("Both Electric.")],
    )
    sink = ListSink()
    _collect(session, fake, sink)
    tools = [s for s in sink.traces[0].steps if s.kind == "tool"]
    assert [(t.tool_call_id, t.parent_step_id, t.step_id) for t in tools] == [
        ("a", 0, 1),
        ("b", 0, 2),
    ]
    assert sink.traces[0].steps[3].round == 1  # the follow-up model call


def _cancel_after(session: Session, fake: FakeModel, sink: ListSink, event_type: str) -> list[str]:
    """Read events until the first `event_type`, then close the stream (the client went away)."""

    async def go() -> list[str]:
        history = [ChatMessage(role="user", content="Tell me about Pikachu")]
        agen = run_agent(history, session, "fake/model", 4, fake, sink=sink)
        seen = []
        async for event in agen:
            seen.append(event.type)
            if event.type == event_type:
                break
        await agen.aclose()
        return seen

    return asyncio.run(go())


def test_cancelled_during_stream_is_recorded_once(session: Session) -> None:
    sink = ListSink()
    fake = FakeModel([_text("Pikachu "), _text("is Electric.")])
    assert _cancel_after(session, fake, sink, "token") == ["token"]
    [trace] = sink.traces
    assert trace.outcome == "cancelled" and not trace.complete and trace.answer == "Pikachu "


def test_cancelled_during_tool_is_recorded_once(session: Session) -> None:
    sink = ListSink()
    _cancel_after(session, _pikachu(), sink, "tool_call")
    [trace] = sink.traces
    assert trace.outcome == "cancelled" and [s.kind for s in trace.steps] == ["model"]


def test_huge_tool_result_is_dropped_and_flagged(session: Session) -> None:
    sink = ListSink()
    events = _collect(session, _pikachu(), sink, limits=TraceLimits(tool_result_bytes=200))
    [trace] = sink.traces
    tool = trace.steps[1]
    assert tool.result is None and tool.result_truncated and tool.entities == ["pokemon:25"]
    assert tool.result_cut_reason == "tool_cap" and tool.result_bytes > 200
    assert trace.truncated_parts == ["tool_result"] and trace.outcome == "answered"
    assert not trace.complete  # the evidence for grounding is gone: never scored
    # The chat itself is unaffected: the full result still reaches the model and the audit log.
    assert events[1].audit["result"]["name"] == "pikachu"


def test_long_answer_and_arguments_are_capped(session: Session) -> None:
    sink = ListSink()
    events = _collect(
        session,
        FakeModel([_text("Pikachu is Electric.")]),
        sink,
        limits=TraceLimits(answer_chars=5),
    )
    assert sink.traces[0].answer == "Pikac" and sink.traces[0].truncated_parts == ["answer"]
    assert not sink.traces[0].complete
    assert "".join(e.data["text"] for e in events if e.type == "token") == "Pikachu is Electric."

    sink = ListSink()
    _collect(session, _pikachu(), sink, limits=TraceLimits(argument_chars=10))
    trace = sink.traces[0]
    assert len(trace.steps[1].arguments) == 10 and trace.truncated_parts == ["arguments"]
    # Arguments only feed routing diagnostics; the answer and its evidence are intact.
    assert trace.truncated and trace.complete and trace.steps[1].arguments_truncated


def test_step_cap_flags_truncation(session: Session) -> None:
    sink = ListSink()
    _collect(session, _pikachu(), sink, limits=TraceLimits(steps=2))
    trace = sink.traces[0]
    assert len(trace.steps) == 2 and trace.truncated_parts == ["steps"] and not trace.complete


def test_streaming_is_identical_with_tracing_on_or_off(session: Session) -> None:
    runs = []
    for sink in (None, NoopSink(), ListSink(), BoundedSink()):
        fake = _pikachu()
        runs.append((_shape(_collect(session, fake, sink)), fake.calls))
    assert all(r == runs[0] for r in runs[1:])


class _Exploding:
    def record(self, trace: EvalTrace) -> None:
        raise RuntimeError(f"boom with {trace.answer}")


def test_sink_failure_never_reaches_the_chat_or_the_log(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    expected = _shape(_collect(session, _pikachu()))
    with caplog.at_level(logging.ERROR):
        events = _collect(session, _pikachu(), _Exploding())
    assert _shape(events) == expected
    assert "RuntimeError" in caplog.text
    assert "Pikachu is Electric" not in caplog.text  # never the answer or tool text


def test_slow_sink_runs_after_the_answer_is_delivered(session: Session) -> None:
    order: list[str] = []

    class Slow:
        def record(self, trace: EvalTrace) -> None:
            order.append("record")
            time.sleep(0.05)

    async def go() -> None:
        history = [ChatMessage(role="user", content="Tell me about Pikachu")]
        async for event in run_agent(history, session, "fake/model", 4, _pikachu(), sink=Slow()):
            order.append(event.type)

    asyncio.run(go())
    assert order[-2:] == ["done", "record"]  # every event, the answer included, came first


def test_nothing_secret_in_a_default_trace(session: Session) -> None:
    sink = ListSink()
    _collect(session, _pikachu(), sink, llm_kwargs={"api_key": SECRET})
    dumped = sink.traces[0].model_dump_json()
    assert SECRET not in dumped
    assert "You are the Pokédex Knowledge Agent" not in dumped  # only the template's fingerprint
    assert len(sink.traces[0].prompt_version) == 16


def test_bounded_sink_never_blocks_and_counts_drops() -> None:
    sink = BoundedSink(maxlen=2)
    for _ in range(5):
        sink.record(EvalTrace(provider="fake", model="fake/model", prompt_version="x"))
    assert len(sink) == 2 and sink.dropped == 3
    assert len(sink.drain()) == 2 and len(sink) == 0


def test_trace_round_trips_through_json(session: Session) -> None:
    sink = ListSink()
    _collect(session, _pikachu(), sink)
    again = EvalTrace.model_validate(json.loads(sink.traces[0].model_dump_json()))
    assert [s.kind for s in again.steps] == ["model", "tool", "model"]


def test_caller_chosen_trace_id_links_the_saved_answer(session: Session) -> None:
    """The chat route can pick the id first and stamp it on the assistant message."""
    import uuid

    chosen = uuid.uuid4()
    sink = ListSink()
    _collect(session, _pikachu(), sink, ref=TraceRef(trace_id=chosen, user_message_id=7))
    assert sink.traces[0].trace_id == chosen and sink.traces[0].ref.user_message_id == 7


def test_a_crash_is_an_error_not_a_cancellation(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("tool bug")

    monkeypatch.setattr("app.agent.loop.execute", broken)
    sink = ListSink()
    with pytest.raises(RuntimeError):
        _collect(session, _pikachu(), sink)
    [trace] = sink.traces
    assert trace.outcome == "error" and not trace.complete


def test_evidence_budget_bounds_the_whole_turn(session: Session) -> None:
    """Each result fits its own cap, but the turn's total is bounded too."""
    probe = ListSink()
    _collect(session, _pikachu(), probe)
    one = len(json.dumps(probe.traces[0].steps[1].result, default=str, separators=(",", ":")))
    budget = TraceLimits(turn_evidence_bytes=int(one * 2.5))  # room for two
    calls = [_tool(i, f"c{i}", "get_pokemon", '{"pokemon": "pikachu"}') for i in range(4)]
    sink = ListSink()
    events = _collect(session, FakeModel(calls, [_text("Electric.")]), sink, limits=budget)
    tools = [s for s in sink.traces[0].steps if s.kind == "tool"]
    kept = [t.result is not None for t in tools]
    assert kept == [True, True, False, False] and tools[-1].result_truncated
    assert [t.result_cut_reason for t in tools] == [None, None, "turn_budget", "turn_budget"]
    assert sink.traces[0].evidence_bytes == 2 * one
    assert sink.traces[0].truncated_parts == ["tool_result"] and not sink.traces[0].complete
    assert sum(1 for e in events if e.type == "tool_result") == 4  # the chat got every result


def test_only_the_cut_call_loses_its_argument_diagnostics(session: Session) -> None:
    fake = FakeModel(
        [
            _tool(0, "a", "get_pokemon", '{"pokemon": "pikachu"}'),  # 22 chars: fits
            _tool(1, "b", "get_pokemon", '{"pokemon": "pikachu", "x": 1}'),  # cut
        ],
        [_text("Electric.")],
    )
    sink = ListSink()
    _collect(session, fake, sink, limits=TraceLimits(argument_chars=25))
    a, b = (s for s in sink.traces[0].steps if s.kind == "tool")
    assert not a.arguments_truncated and b.arguments_truncated
    assert sink.traces[0].complete  # answer and evidence intact: still scorable


def test_answer_and_tool_output_never_serialise(session: Session) -> None:
    """The persistence boundary: a dumped trace carries metadata and evidence refs only."""
    sink = ListSink()
    _collect(session, _pikachu(), sink)
    trace = sink.traces[0]
    assert trace.answer and trace.steps[1].result  # held in memory for evaluation
    dumped = trace.model_dump()
    assert "answer" not in dumped and all("result" not in s for s in dumped["steps"])
    text = trace.model_dump_json()
    assert "Pikachu is Electric" not in text and "Mouse" not in text  # no answer, no tool output
    assert dumped["steps"][1]["entities"] == ["pokemon:25"]


def test_a_key_echoed_into_tool_arguments_is_redacted(session: Session) -> None:
    pasted = "sk-ant-test-" + "x" * 30  # key-shaped (the pre-commit hook allows the test prefix)
    fake = FakeModel(
        [_tool(0, "c1", "semantic_search", json.dumps({"query": f"pokemon {pasted}"}))],
        [_text("No match.")],
    )
    sink = ListSink()
    _collect(session, fake, sink)
    assert pasted not in sink.traces[0].model_dump_json()
    assert "[redacted]" in sink.traces[0].steps[1].arguments


def test_evaluator_off_builds_no_trace(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec G4: with no sink, or NoopSink, nothing is traced or sized at all."""
    built: list[object] = []
    real = trace_module.EvalTrace

    def counting(*args: Any, **kwargs: Any) -> EvalTrace:
        trace = real(*args, **kwargs)
        built.append(trace)
        return trace

    monkeypatch.setattr("app.agent.loop.EvalTrace", counting)
    for sink in (None, NoopSink()):
        _collect(session, _pikachu(), sink)
    assert built == []
    _collect(session, _pikachu(), ListSink())
    assert len(built) == 1


def test_limits_are_recorded_on_the_trace_and_come_from_settings(session: Session) -> None:
    sink = ListSink()
    _collect(session, _pikachu(), sink)
    assert sink.traces[0].limits.tool_result_bytes == 256_000  # the production default
    assert sink.traces[0].model_dump()["limits"]["turn_evidence_bytes"] == 1_000_000
    custom = TraceLimits(name="D", tool_result_bytes=524_288, turn_evidence_bytes=5_242_880)
    sink = ListSink()
    _collect(session, _pikachu(), sink, limits=custom)
    assert sink.traces[0].limits == custom


def test_unserialisable_result_is_cut_with_its_reason() -> None:
    trace = EvalTrace(provider="fake", model="fake/model", prompt_version="x")
    circular: list = []
    circular.append(circular)
    kept, size, reason = trace.admit_result(circular)
    assert (kept, size, reason) == (None, None, "unserialisable")
    assert trace.truncated_parts == ["tool_result"]


class _UntouchableChunk:
    """A streamed chunk whose trace-only fields fail if read: proves the off path ignores them."""

    def __init__(self, text: str) -> None:
        self.choices = [NS(delta=NS(content=text, tool_calls=None))]

    @property
    def id(self) -> str:
        raise AssertionError("response id read with the evaluator off")

    @property
    def usage(self) -> object:
        raise AssertionError("token usage read with the evaluator off")


def test_evaluator_off_reads_nothing_beyond_the_answer(session: Session) -> None:
    for sink in (None, NoopSink()):
        events = _collect(session, FakeModel([_UntouchableChunk("Pikachu is Electric.")]), sink)
        assert [e.type for e in events] == ["token", "done"]
