"""Persisted chat history: storage helpers and the /chat round trip."""

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import chat_store, routes
from app.agent.loop import AgentEvent
from app.main import app


def test_history_replays_turns_in_order_and_skips_empty_failures(session: Session) -> None:
    conv = chat_store.create_conversation(session, "  Tell me   about Pikachu ", "fake/model")
    assert conv.title == "Tell me about Pikachu"
    chat_store.add_message(session, conv, "user", "Tell me about Pikachu")
    chat_store.add_message(session, conv, "assistant", "", error="API key missing")
    chat_store.add_message(session, conv, "user", "And Raichu?")
    chat_store.add_message(session, conv, "assistant", "Raichu is its evolution.")
    history = chat_store.history(session, conv)
    assert [(m.role, m.content) for m in history] == [
        ("user", "Tell me about Pikachu"),
        ("user", "And Raichu?"),
        ("assistant", "Raichu is its evolution."),
    ]


def test_tool_calls_are_stored_and_oversized_results_clipped(session: Session) -> None:
    conv = chat_store.create_conversation(session, "q", "fake/model")
    msg = chat_store.add_message(session, conv, "assistant", "answer")
    chat_store.add_tool_call(
        session,
        msg,
        name="get_pokemon",
        arguments='{"pokemon": "pikachu"}',
        ok=True,
        result={"name": "pikachu"},
        entities=["pokemon:25"],
        duration_ms=4,
    )
    chat_store.add_tool_call(
        session,
        msg,
        name="search_pokemon",
        arguments="{bad json",
        ok=True,
        result={"blob": "x" * (chat_store.MAX_RESULT_CHARS + 10)},
        entities=[],
        duration_ms=3,
    )
    session.flush()
    session.refresh(msg)
    first, second = msg.tool_calls
    assert first.arguments == {"pokemon": "pikachu"} and first.result == {"name": "pikachu"}
    assert second.arguments == {"raw": "{bad json"} and second.result["truncated"] is True

    detail = chat_store.conversation_detail(session, conv.id)
    assert detail is not None and detail.messages[0].entities == ["pokemon:25"]
    assert [t.name for t in detail.messages[0].tools] == ["get_pokemon", "search_pokemon"]


def _answer_with_lookup(session: Session, conv: Any, question: str, pokemon: str) -> None:
    chat_store.add_message(session, conv, "user", question)
    msg = chat_store.add_message(session, conv, "assistant", f"About {pokemon}.")
    chat_store.add_tool_call(
        session,
        msg,
        name="get_pokemon",
        arguments=json.dumps({"pokemon": pokemon}),
        ok=True,
        result={"name": pokemon},
        entities=[],
        duration_ms=1,
    )


def test_history_replays_the_tool_calls_behind_each_answer(session: Session) -> None:
    conv = chat_store.create_conversation(session, "q", "fake/model")
    for name in ("gengar", "pikachu", "bulbasaur"):
        _answer_with_lookup(session, conv, f"Tell me about {name}", name)
    session.flush()

    replay = chat_store.history(session, conv)
    assert [m.role for m in replay] == ["user", "assistant", "tool", "assistant"] * 3
    calls = [m for m in replay if m.tool_calls]
    assert [json.loads(c.tool_calls[0]["function"]["arguments"]) for c in calls] == [
        {"pokemon": "gengar"},
        {"pokemon": "pikachu"},
        {"pokemon": "bulbasaur"},
    ]
    results = [m for m in replay if m.role == "tool"]
    assert [r.tool_call_id for r in results] == [c.tool_calls[0]["id"] for c in calls]
    # The two most recent answers replay their results; older ones say the call ran.
    assert "omitted" in json.loads(results[0].content)
    assert json.loads(results[1].content) == {"name": "pikachu"}
    assert json.loads(results[2].content) == {"name": "bulbasaur"}


def test_list_and_delete(session: Session) -> None:
    conv = chat_store.create_conversation(session, "hello", "fake/model")
    chat_store.add_message(session, conv, "user", "hello")
    summaries = {s.id: s for s in chat_store.list_conversations(session)}
    assert summaries[conv.id].message_count == 1
    assert chat_store.delete_conversation(session, conv.id)
    assert chat_store.get_conversation(session, conv.id) is None
    assert not chat_store.delete_conversation(session, uuid.uuid4())


# --- HTTP round trip (commits for real, so it cleans up after itself) --------------------------


@pytest.fixture
def client(migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(routes, "get_engine", lambda: migrated_engine)

    def session_override():
        with Session(migrated_engine) as s:
            yield s

    app.dependency_overrides[routes.get_session] = session_override
    yield TestClient(app)
    app.dependency_overrides.clear()


def _fake_agent(*events: AgentEvent):
    async def agent(history: Any, *_: Any, **__: Any):
        agent.history = history
        for event in events:
            yield event

    return agent


def test_chat_persists_conversation_and_tool_audit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _fake_agent(
        AgentEvent(
            type="tool_result",
            data={"id": "c1", "name": "get_pokemon", "ok": True, "entities": ["pokemon:25"]},
            audit={
                "arguments": '{"pokemon": "pikachu"}',
                "result": {"name": "pikachu"},
                "duration_ms": 5,
            },
        ),
        AgentEvent(type="token", data={"text": "Pikachu is Electric."}),
        AgentEvent(type="done", data={}),
    )
    monkeypatch.setattr(routes, "run_agent", fake)

    response = client.post("/chat", json={"message": "Tell me about Pikachu"})
    assert response.text.startswith("event: conversation\n")
    assert '"result"' not in response.text  # audit data is never streamed
    conv_id = response.text.split('"id": "')[1].split('"')[0]

    detail = client.get(f"/conversations/{conv_id}").json()
    try:
        assert [(m["role"], m["content"]) for m in detail["messages"]] == [
            ("user", "Tell me about Pikachu"),
            ("assistant", "Pikachu is Electric."),
        ]
        assert detail["messages"][1]["entities"] == ["pokemon:25"]

        # A follow-up replays stored history from the server, not from the browser.
        monkeypatch.setattr(routes, "run_agent", follow := _fake_agent(AgentEvent(type="done")))
        client.post("/chat", json={"message": "And Raichu?", "conversation_id": conv_id})
        # ...including the lookup behind the earlier answer, so the model knows it checked.
        assert [(m.role, m.content) for m in follow.history if m.role != "tool"] == [
            ("user", "Tell me about Pikachu"),
            ("assistant", None),
            ("assistant", "Pikachu is Electric."),
            ("user", "And Raichu?"),
        ]
        replayed_call = follow.history[1].tool_calls[0]["function"]
        assert replayed_call["name"] == "get_pokemon"
        assert follow.history[2].role == "tool" and "pikachu" in follow.history[2].content
        listed = {c["id"]: c for c in client.get("/conversations").json()}
        assert listed[conv_id]["message_count"] == 4
    finally:
        assert client.delete(f"/conversations/{conv_id}").status_code == 204
    assert client.get(f"/conversations/{conv_id}").status_code == 404


def test_interrupted_stream_still_records_partial_answer(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No done/error event: the stream ends early, as when the user presses Stop.
    monkeypatch.setattr(
        routes, "run_agent", _fake_agent(AgentEvent(type="token", data={"text": "Partial"}))
    )
    response = client.post("/chat", json={"message": "Long question"})
    conv_id = response.text.split('"id": "')[1].split('"')[0]
    try:
        last = client.get(f"/conversations/{conv_id}").json()["messages"][-1]
        assert last["content"] == "Partial" and "Stopped" in last["error"]
    finally:
        client.delete(f"/conversations/{conv_id}")


def test_chat_validation(client: TestClient) -> None:
    assert client.post("/chat", json={"message": "hi", "model": "evil/model"}).status_code == 400
    assert client.post("/chat", json={"message": ""}).status_code == 422
    assert client.post("/chat", json={"message": "x" * 5000}).status_code == 422
    unknown = {"message": "hi", "conversation_id": str(uuid.uuid4())}
    assert client.post("/chat", json=unknown).status_code == 404
