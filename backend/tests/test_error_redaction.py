"""F5: a provider's error text can echo part of a request or a key. Before it's shown
or saved, it's scrubbed of the call's own key (any shape) and of anything key-shaped."""

from collections.abc import Iterator
from typing import Any

import litellm
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import credentials, routes
from app.agent.loop import friendly_error, run_agent, scrub
from app.main import app

# The call's own key, in a shape no pattern knows (as an LM Studio token might be). Built at
# runtime, like SHAPED, so the secret scanners never see a key-like literal in this file.
OWN_KEY = "lmtok-" + "Zq8" * 6
# Someone else's key-shaped string, built at runtime so nothing key-shaped is committed.
SHAPED = "sk-ant-api03-" + "Q" * 40


def _provider_error() -> Exception:
    """An error LiteLLM doesn't classify, so friendly_error falls back to quoting its text."""
    return litellm.exceptions.BadRequestError(
        f"invalid request: key {OWN_KEY} rejected; also saw {SHAPED}",
        model="x",
        llm_provider="anthropic",
    )


def test_the_quoted_provider_text_is_scrubbed() -> None:
    message = friendly_error(_provider_error(), "anthropic/claude-x", secrets=[OWN_KEY])
    assert OWN_KEY not in message and SHAPED not in message
    assert message.count("[redacted]") == 2 and message.startswith("anthropic returned an error")


def test_lm_studio_not_running_gets_the_start_your_server_message() -> None:
    # What LiteLLM raised in the desktop app with LM Studio closed.
    exc = litellm.exceptions.InternalServerError(
        message="Lm_studioException - Connection error.", model="x", llm_provider="lm_studio"
    )
    message = friendly_error(exc, "lm_studio/local/qwen/qwen3.5-9b")
    assert message.startswith("Couldn't reach the LM Studio server")
    # Any other server error still quotes the (scrubbed) provider text.
    other = litellm.exceptions.InternalServerError(
        message="overloaded", model="x", llm_provider="openai"
    )
    assert friendly_error(other, "openai/gpt-x").startswith("openai returned an error")


def test_scrub_leaves_short_values_and_ordinary_text_alone() -> None:
    assert scrub("the lm-studio server said no", ["lm"]) == "the lm-studio server said no"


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


def test_a_sentinel_key_in_a_provider_error_never_reaches_the_client_or_user_db(
    client: TestClient, migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(**_: Any) -> Any:
        raise _provider_error()

    monkeypatch.setattr(credentials, "call_kwargs", lambda *a, **k: {"api_key": OWN_KEY})
    monkeypatch.setattr(routes, "run_agent", lambda *a, **k: run_agent(*a, completion=failing, **k))

    response = client.post("/chat", json={"message": "hi"})
    assert "event: error" in response.text and "[redacted]" in response.text
    assert OWN_KEY not in response.text and SHAPED not in response.text

    # Every column of every table in user.db.
    with migrated_engine.connect() as db:
        tables = [
            t for (t,) in db.exec_driver_sql("select name from sqlite_master where type='table'")
        ]
        for table in tables:
            for row in db.exec_driver_sql(f'select * from "{table}"'):
                dump = " ".join(str(v) for v in row)
                assert OWN_KEY not in dump and SHAPED not in dump, table
        stored = db.exec_driver_sql(
            "select error from messages where role = 'assistant'"
        ).fetchall()
    assert stored and all("[redacted]" in (e or "") for (e,) in stored)
