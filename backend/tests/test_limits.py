"""Operational limits on model calls (PR A). Fake providers only: a scripted fake model, or
a fake OpenAI-compatible server on 127.0.0.1 driven through real LiteLLM. No paid calls."""

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import routes
from app.agent import limits
from app.agent.loop import AgentEvent, ChatMessage, _stream_step, run_agent
from app.main import app
from tests.test_agent_loop import FakeModel, _text

# --- a fake OpenAI-compatible server --------------------------------------------------------


def _chunk(content: str, finish: str | None = None) -> bytes:
    body = {
        "id": "fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "fake-model",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}],
    }
    return f"data: {json.dumps(body)}\n\n".encode()


class FakeServer:
    """`script(request_number, handler)` answers each POST; requests are counted."""

    def __init__(self, script: Any) -> None:
        self.requests = 0
        self.disconnected = threading.Event()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                server.requests += 1
                script(server.requests, self, server)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def kwargs(self) -> dict[str, Any]:
        """What app.lm_studio.call_kwargs produces for a server, minus the keychain lookup."""
        port = self.httpd.server_address[1]
        return {
            "model": "lm_studio/fake-model",
            "api_base": f"http://127.0.0.1:{port}/v1",
            "api_key": "not-needed",
        }

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _stream_headers(h: BaseHTTPRequestHandler) -> None:
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.end_headers()


def _answer(h: BaseHTTPRequestHandler, text: str = "Pikachu is Electric.") -> None:
    _stream_headers(h)
    h.wfile.write(_chunk(text) + _chunk("", finish="stop") + b"data: [DONE]\n\n")


def _rate_limited(h: BaseHTTPRequestHandler) -> None:
    body = b'{"error": {"message": "slow down", "type": "rate_limit"}}'
    h.send_response(429)
    h.send_header("Content-Type", "application/json")
    h.send_header("Retry-After", "0")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


@pytest.fixture
def server_factory() -> Iterator[Any]:
    made: list[FakeServer] = []

    def make(script: Any) -> FakeServer:
        made.append(FakeServer(script))
        return made[-1]

    yield make
    for s in made:
        s.close()


def _agent(session: Session, llm_kwargs: dict[str, Any], model: str = "lm_studio/test/fake-model"):
    async def collect() -> list[AgentEvent]:
        history = [ChatMessage(role="user", content="Tell me about Pikachu")]
        return [e async for e in run_agent(history, session, model, 2, llm_kwargs=llm_kwargs)]

    return asyncio.run(collect())


# --- per-call limits ------------------------------------------------------------------------


def test_every_provider_gets_a_timeout_an_output_cap_and_no_hidden_retries(
    session: Session,
) -> None:
    for model, timeout in (
        ("anthropic/claude-x", 120),
        ("openai/gpt-x", 120),
        ("lm_studio/local/qwen", 300),
    ):
        fake = FakeModel([_text("ok")])
        asyncio.run(_collect(run_agent([_q()], session, model, 2, fake)))
        assert fake.kwargs["timeout"] == timeout, model
        assert fake.kwargs["max_tokens"] == 2048, model
        assert fake.kwargs["max_retries"] == 0, model


def test_a_callers_own_kwargs_win_over_the_defaults(session: Session) -> None:
    fake = FakeModel([_text("ok")])
    events = asyncio.run(
        _collect(run_agent([_q()], session, "fake/model", 2, fake, llm_kwargs={"max_tokens": 1536}))
    )
    assert fake.kwargs["max_tokens"] == 1536 and events[-1].type == "done"


def test_a_hanging_provider_ends_at_the_timeout_with_a_clear_message(
    session: Session, server_factory: Any
) -> None:
    server = server_factory(lambda n, h, s: time.sleep(10))  # never answers
    started = time.monotonic()
    events = _agent(session, {**server.kwargs, "timeout": 0.5})
    assert events[-1].type == "error"
    assert events[-1].data["message"] == limits.timeout_message(0.5)
    assert time.monotonic() - started < 5
    assert server.requests == 1  # a timeout is never retried


def test_a_stall_after_the_first_token_also_times_out(
    session: Session, server_factory: Any
) -> None:
    def stall(n: int, h: BaseHTTPRequestHandler, s: FakeServer) -> None:
        _stream_headers(h)
        h.wfile.write(_chunk("Pikachu "))
        h.wfile.flush()
        time.sleep(10)

    server = server_factory(stall)
    events = _agent(session, {**server.kwargs, "timeout": 0.5})
    assert [e.type for e in events] == ["token", "error"]
    assert events[-1].data["message"] == limits.timeout_message(0.5)
    assert server.requests == 1


def test_a_429_is_retried_with_retry_after_then_succeeds(
    session: Session, server_factory: Any
) -> None:
    server = server_factory(lambda n, h, s: _rate_limited(h) if n == 1 else _answer(h))
    events = _agent(session, server.kwargs)
    assert [e.type for e in events] == ["token", "done"]
    assert server.requests == 2


def test_retries_stop_after_the_limit_and_the_sdk_adds_none(
    session: Session, server_factory: Any
) -> None:
    server = server_factory(lambda n, h, s: _rate_limited(h))
    events = _agent(session, server.kwargs)
    assert events[-1].type == "error" and "rate-limiting" in events[-1].data["message"]
    assert server.requests == 3  # 1 + llm_retries (2); the OpenAI SDK's own retries are off


def test_an_error_after_the_first_token_is_not_retried(
    session: Session, server_factory: Any
) -> None:
    def drop(n: int, h: BaseHTTPRequestHandler, s: FakeServer) -> None:
        _stream_headers(h)
        h.wfile.write(_chunk("Pikachu ") + b"data: {not json\n\n")

    server = server_factory(drop)
    events = _agent(session, server.kwargs)
    assert events[0].type == "token" and events[-1].type == "error"
    assert server.requests == 1


def test_stopping_mid_stream_closes_the_providers_stream(server_factory: Any) -> None:
    def slow(n: int, h: BaseHTTPRequestHandler, s: FakeServer) -> None:
        _stream_headers(h)
        try:
            for i in range(100):
                h.wfile.write(_chunk(f"word{i} "))
                h.wfile.flush()
                time.sleep(0.1)
        except OSError:
            s.disconnected.set()

    server = server_factory(slow)

    async def first_token_then_stop() -> str:
        import litellm

        steps = _stream_step(
            litellm.acompletion, "lm_studio/test/fake-model", [_q().for_llm()], server.kwargs, None
        )
        text, _ = await anext(steps)
        await steps.aclose()  # what a Stop or a disconnect does to the agent's generator
        return text or ""

    assert asyncio.run(first_token_then_stop()).startswith("word0")
    assert server.disconnected.wait(5), "the provider kept streaming after Stop"


# --- with_retries policy --------------------------------------------------------------------


def test_a_retry_after_longer_than_the_cap_fails_now() -> None:
    import httpx
    import litellm

    calls = 0

    async def start() -> None:
        nonlocal calls
        calls += 1
        request = httpx.Request("POST", "http://x")
        response = httpx.Response(429, headers={"retry-after": "600"}, request=request)
        raise litellm.exceptions.RateLimitError(
            "slow down", llm_provider="x", model="y", response=response
        )

    with pytest.raises(litellm.exceptions.RateLimitError):
        asyncio.run(limits.with_retries(start, retries=2))
    assert calls == 1


# --- per-process limits ---------------------------------------------------------------------


def test_the_rate_limit_allows_its_per_minute_budget_then_refills() -> None:
    bucket = limits.RateLimiter()
    assert all(bucket.allow(30, now=0.0) for _ in range(30))
    assert not bucket.allow(30, now=0.0)  # the 31st within the minute
    assert bucket.allow(30, now=2.0)  # 2 s refills one


def test_lm_studio_runs_one_at_a_time_per_server_and_cloud_two() -> None:
    slots = limits.Slots()
    a = slots.try_take("lm_studio/desk/qwen")
    assert a and slots.try_take("lm_studio/desk/gemma") is None  # same server
    assert slots.try_take("lm_studio/laptop/qwen")  # another server has its own slot
    assert slots.try_take("anthropic/x") and slots.try_take("openai/y")
    assert slots.try_take("anthropic/z") is None  # two cloud runs at once
    slots.give_back(a)
    assert slots.try_take("lm_studio/desk/gemma")


@pytest.fixture
def client(migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(routes, "get_engine", lambda: migrated_engine)

    def session_override() -> Iterator[Session]:
        with Session(migrated_engine) as s:
            yield s

    app.dependency_overrides[routes.get_session] = session_override
    test_client = TestClient(app)
    existing = {c["id"] for c in test_client.get("/conversations").json()}
    yield test_client
    # The /chat round trips commit for real: remove what this test created.
    for c in test_client.get("/conversations").json():
        if c["id"] not in existing:
            test_client.delete(f"/conversations/{c['id']}")
    app.dependency_overrides.clear()


def _done_agent(*_: Any, **__: Any) -> Any:
    async def agent() -> Any:
        yield AgentEvent(type="token", data={"text": "ok"})
        yield AgentEvent(type="done", data={})

    return agent()


def test_chat_is_refused_while_every_slot_is_busy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "run_agent", _done_agent)
    model = routes.get_settings().llm_models[0]
    held = [
        limits.slots.try_take(model) for _ in range(routes.get_settings().llm_concurrency_cloud)
    ]
    before = len(client.get("/conversations").json())
    response = client.post("/chat", json={"message": "hi"})
    assert response.status_code == 409 and response.json()["detail"] == limits.BUSY
    assert len(client.get("/conversations").json()) == before  # nothing saved
    for key in held:
        limits.slots.give_back(key)  # type: ignore[arg-type]
    assert client.post("/chat", json={"message": "hi"}).status_code == 200


def test_chat_is_refused_over_the_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "run_agent", _done_agent)
    monkeypatch.setattr(limits.rate_limiter, "allow", lambda per_minute: False)
    response = client.post("/chat", json={"message": "hi"})
    assert response.status_code == 429 and response.json()["detail"] == limits.TOO_MANY


def test_a_finished_chat_gives_its_slot_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "run_agent", _done_agent)
    for _ in range(5):  # more than the cloud limit, one after another
        assert "event: done" in client.post("/chat", json={"message": "hi"}).text
    assert limits.slots.available(routes.get_settings().llm_models[0])


def test_losing_the_race_for_the_last_slot_ends_with_a_busy_event() -> None:
    limits.slots.try_take("lm_studio/desk/qwen")

    async def never() -> Any:
        raise AssertionError("must not run")
        yield ""

    async def collect() -> list[str]:
        return [c async for c in limits.guarded("lm_studio/desk/qwen", never(), lambda: "busy")]

    assert asyncio.run(collect()) == ["busy"]


# --- helpers --------------------------------------------------------------------------------


def _q() -> ChatMessage:
    return ChatMessage(role="user", content="Tell me about Pikachu")


async def _collect(stream: Any) -> list[AgentEvent]:
    return [e async for e in stream]
