"""The side panel's evaluator: /evals/cases and the streamed /evals/run."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app import routes
from app.main import app
from evals.cases import CASES
from evals.run import Outcome


@pytest.fixture
def client(migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(routes, "get_engine", lambda: migrated_engine)
    return TestClient(app)


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for raw in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in raw.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_cases_list_every_case() -> None:
    body = TestClient(app).get("/evals/cases").json()
    assert [c["id"] for c in body] == [c.id for c in CASES]


def test_retrieval_run_streams_each_case_and_survives_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = [c for c in CASES if c.category == "lookup"]
    broken = cases[0].id

    def fake_check(_session: Any, case: Any) -> Outcome:
        if case.id == broken:
            raise RuntimeError("tool exploded")
        return Outcome(case, True)

    monkeypatch.setattr(routes, "check_retrieval", fake_check)
    events = _events(client.post("/evals/run", json={"category": "lookup"}).text)

    assert events[0] == ("start", {"total": len(cases), "levels": ["retrieval"], "model": None})
    results = [data for kind, data in events if kind == "result"]
    assert [r["id"] for r in results] == [c.id for c in cases]
    failed = next(r for r in results if r["id"] == broken)
    assert not failed["passed"] and "tool exploded" in failed["detail"]
    assert events[-1] == ("done", {"retrieval": {"passed": len(cases) - 1, "total": len(cases)}})


def test_agent_run_needs_an_enabled_ready_model(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes.settings_store, "enabled_models", lambda _s: ["anthropic/test"])
    monkeypatch.setattr(routes.credentials, "is_ready", lambda *_a: (False, ["ANTHROPIC_API_KEY"]))
    not_enabled = client.post("/evals/run", json={"agent": True, "model": "openai/other"})
    assert not_enabled.status_code == 400 and "not enabled" in not_enabled.text
    no_key = client.post("/evals/run", json={"agent": True})
    assert no_key.status_code == 400 and "ANTHROPIC_API_KEY" in no_key.text


def test_agent_run_adds_an_agent_level(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes.settings_store, "enabled_models", lambda _s: ["anthropic/test"])
    monkeypatch.setattr(routes.credentials, "is_ready", lambda *_a: (True, []))
    monkeypatch.setattr(routes.credentials, "call_kwargs", lambda *_a: {})
    monkeypatch.setattr(routes, "check_retrieval", lambda _s, case: Outcome(case, True))

    async def fake_agent(_session: Any, case: Any, model: str) -> Outcome:
        return Outcome(case, False, f"routing via {model}")

    monkeypatch.setattr(routes, "check_agent", fake_agent)
    events = _events(client.post("/evals/run", json={"agent": True, "category": "graph"}).text)
    n = sum(c.category == "graph" for c in CASES)
    assert events[0][1] == {
        "total": 2 * n,
        "levels": ["retrieval", "agent"],
        "model": "anthropic/test",
    }
    agent_results = [d for k, d in events if k == "result" and d["level"] == "agent"]
    assert len(agent_results) == n and agent_results[0]["detail"] == "routing via anthropic/test"
    assert events[-1][1]["agent"] == {"passed": 0, "total": n}


def test_run_validates_category_and_origin(client: TestClient) -> None:
    assert client.post("/evals/run", json={"category": "nope"}).status_code == 422
    evil = client.post("/evals/run", json={}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
