"""Agent loop tests with a scripted fake model (no API key or network needed)."""

import asyncio
import json
from types import SimpleNamespace as NS
from typing import Any

import litellm
from sqlalchemy.orm import Session

from app.agent.loop import AgentEvent, ChatMessage, run_agent


def _text(text: str) -> NS:
    return NS(choices=[NS(delta=NS(content=text, tool_calls=None))])


def _tool(index: int, id_: str | None, name: str | None, args: str | None) -> NS:
    call = NS(index=index, id=id_, function=NS(name=name, arguments=args))
    return NS(choices=[NS(delta=NS(content=None, tool_calls=[call]))])


class FakeModel:
    """Replays one scripted list of chunks per call and records what it was sent."""

    def __init__(self, *steps: list[NS]) -> None:
        self.steps = list(steps)
        self.calls: list[list[dict[str, Any]]] = []

    async def __call__(
        self, *, model: str, messages: list[dict], tools: list, stream: bool, **kwargs: Any
    ):
        assert stream and tools
        self.kwargs = kwargs
        self.calls.append([dict(m) for m in messages])
        chunks = self.steps.pop(0)

        async def gen():
            for chunk in chunks:
                yield chunk

        return gen()


def _run(session: Session, fake: Any, question: str = "Tell me about Pikachu", steps: int = 4):
    async def collect() -> list[AgentEvent]:
        history = [ChatMessage(role="user", content=question)]
        return [e async for e in run_agent(history, session, "fake/model", steps, fake)]

    return asyncio.run(collect())


def test_tool_call_then_answer(session: Session) -> None:
    fake = FakeModel(
        # Arguments arrive split across chunks, as real providers stream them.
        [_tool(0, "call_1", "get_pokemon", '{"poke'), _tool(0, None, None, 'mon": "pikachu"}')],
        [_text("Pikachu is "), _text("weak to **Ground**.")],
    )
    events = _run(session, fake)

    assert [e.type for e in events] == ["tool_call", "tool_result", "token", "token", "done"]
    assert events[1].data == {
        "id": "call_1",
        "name": "get_pokemon",
        "ok": True,
        "entities": ["pokemon:25"],
    }
    # The second model call saw the tool result from the database.
    tool_msg = fake.calls[1][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_1"
    assert json.loads(tool_msg["content"])["matchups"]["weak_to"] == {"ground": 2.0}
    assert fake.calls[0][0]["role"] == "system"


def test_invalid_tool_call_is_reported_back_to_model(session: Session) -> None:
    fake = FakeModel(
        [_tool(0, "c1", "get_pokemon", '{"pokemon": "missingno"}')],
        [_text("Not in the knowledge base.")],
    )
    events = _run(session, fake)
    assert events[1].data["ok"] is False
    assert "missingno" in fake.calls[1][-1]["content"]


def test_provider_auth_error_becomes_friendly_event(session: Session) -> None:
    async def failing(**_: Any):
        raise litellm.exceptions.AuthenticationError(
            message="no key", llm_provider="anthropic", model="claude"
        )

    events = _run(session, failing)
    assert [e.type for e in events] == ["error"]
    assert "API key" in events[0].data["message"]


def test_step_limit_stops_runaway_loops(session: Session) -> None:
    loop_step = [_tool(0, "c", "count_by_type", "{}")]
    events = _run(session, FakeModel(loop_step, loop_step), steps=2)
    assert events[-1].type == "error" and "2 tool steps" in events[-1].data["message"]


def test_reply_with_no_text_is_an_error_not_a_blank_answer(session: Session) -> None:
    # A thinking model can stream only hidden reasoning, then stop: no text, no tool call.
    reasoning_only = [NS(choices=[NS(delta=NS(content=None, tool_calls=None))])]
    events = _run(session, FakeModel(reasoning_only))
    assert [e.type for e in events] == ["error"]
    assert "without writing an answer" in events[0].data["message"]


def test_empty_last_step_after_text_still_counts_as_answered(session: Session) -> None:
    fake = FakeModel(
        [_text("Let me check."), _tool(0, "c1", "get_pokemon", '{"pokemon": "pikachu"}')],
        [],
    )
    assert _run(session, fake)[-1].type == "done"


def test_text_on_both_sides_of_a_tool_call_is_separated(session: Session) -> None:
    fake = FakeModel(
        [_text("Let me check."), _tool(0, "c1", "get_pokemon", '{"pokemon": "pikachu"}')],
        [_text("Pikachu is Electric.")],
    )
    text = "".join(e.data["text"] for e in _run(session, fake) if e.type == "token")
    assert text == "Let me check.\n\nPikachu is Electric."


def test_replayed_tool_calls_reach_the_model(session: Session) -> None:
    history = [
        ChatMessage(role="user", content="Tell me about Pikachu"),
        ChatMessage(
            role="assistant",
            content=None,
            tool_calls=[
                {
                    "id": "history_1",
                    "type": "function",
                    "function": {"name": "get_pokemon", "arguments": '{"pokemon": "pikachu"}'},
                }
            ],
        ),
        ChatMessage(role="tool", content='{"name": "pikachu"}', tool_call_id="history_1"),
        ChatMessage(role="assistant", content="Pikachu is Electric."),
        ChatMessage(role="user", content="Did you look that up?"),
    ]
    fake = FakeModel([_text("Yes, with get_pokemon.")])

    async def collect() -> None:
        async for _ in run_agent(history, session, "fake/model", 2, fake):
            pass

    asyncio.run(collect())
    sent = fake.calls[0][1:]  # after the system prompt
    assert [m["role"] for m in sent] == ["user", "assistant", "tool", "assistant", "user"]
    assert sent[1]["content"] is None and sent[1]["tool_calls"][0]["id"] == "history_1"
    assert sent[2] == {
        "role": "tool",
        "content": '{"name": "pikachu"}',
        "tool_call_id": "history_1",
    }
    assert "tool_calls" not in sent[0] and "tool_call_id" not in sent[3]


def test_misspelled_names_get_suggestions_not_silent_swaps(session: Session) -> None:
    fake = FakeModel(
        [_tool(0, "c1", "get_pokemon", '{"pokemon": "pikachuu"}')],
        [_text("Did you mean Pikachu?")],
    )
    events = _run(session, fake)
    assert events[1].data["ok"] is False  # never answered as if it were Pikachu
    error = json.loads(fake.calls[1][-1]["content"])["error"]
    assert "Closest names: pikachu" in error
