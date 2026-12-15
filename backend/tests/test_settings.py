"""Settings: API keys in the OS credential store (faked in memory here) and UI-managed models."""

from collections.abc import Iterator
from typing import Any, Self

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError
from sqlalchemy.orm import Session

from app import credentials, lm_studio, providers, routes, settings_store
from app.agent.loop import AgentEvent
from app.db import get_session
from app.main import app

REAL_LOOKING_KEY = "sk-ant-test-0123456789abcdefWXYZ"


class MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.store.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch: pytest.MonkeyPatch) -> Iterator[MemoryKeyring]:
    """Never touch the developer's real Credential Manager from tests."""
    original = keyring.get_keyring()
    fake = MemoryKeyring()
    keyring.set_keyring(fake)
    for _, env_var in credentials.KEY_PROVIDERS.values():
        monkeypatch.delenv(env_var, raising=False)
    yield fake
    keyring.set_keyring(original)


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    def override() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_save_masks_and_never_returns_the_key(
    client: TestClient, memory_keyring: MemoryKeyring
) -> None:
    response = client.put("/settings/keys/anthropic", json={"key": f"  {REAL_LOOKING_KEY}  "})
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] and body["source"] == "keychain" and body["hint"] == "••••WXYZ"
    assert memory_keyring.store[(credentials.SERVICE, "anthropic")] == REAL_LOOKING_KEY
    full = client.get("/settings").text
    assert REAL_LOOKING_KEY not in full and "WXYZ" in full


def test_bad_keys_are_rejected_without_echoing_them(client: TestClient) -> None:
    short = client.put("/settings/keys/anthropic", json={"key": "sk-short"})
    assert short.status_code == 422 and "sk-short" not in short.text
    spaced = client.put("/settings/keys/openai", json={"key": "sk-has a space inside 0123456789"})
    assert spaced.status_code == 422 and "has a space" not in spaced.text
    unknown = client.put("/settings/keys/evilcorp", json={"key": REAL_LOOKING_KEY})
    assert unknown.status_code == 422 and REAL_LOOKING_KEY not in unknown.text


def test_environment_overrides_keychain(monkeypatch: pytest.MonkeyPatch) -> None:
    credentials.save("anthropic", REAL_LOOKING_KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-from-env-0123456789abcd")
    found = credentials.resolve("anthropic")
    assert found is not None and found.source == "environment" and found.value.endswith("abcd")


def test_delete_removes_keychain_copy(client: TestClient) -> None:
    client.put("/settings/keys/openai", json={"key": REAL_LOOKING_KEY})
    after = client.delete("/settings/keys/openai").json()
    assert after["configured"] is False and after["hint"] is None
    assert client.delete("/settings/keys/openai").status_code == 200  # idempotent


def test_cross_site_requests_are_refused(client: TestClient) -> None:
    evil = {"Origin": "https://evil.example"}
    assert client.get("/settings", headers=evil).status_code == 403
    assert (
        client.put(
            "/settings/keys/anthropic", json={"key": REAL_LOOKING_KEY}, headers=evil
        ).status_code
        == 403
    )
    ours = {"Origin": "http://localhost:3000"}
    assert client.get("/settings", headers=ours).status_code == 200


LOCAL_QWEN = "lm_studio/local/qwen/qwen3-8b"


def test_models_are_validated_saved_and_drive_readiness(client: TestClient) -> None:
    for bad in ("notaprovider/x", "ollama/llama3.1", "lm_studio/Bad Id/x", "lm_studio/local/"):
        assert client.put("/settings/models", json={"models": [bad]}).status_code == 422

    saved = client.put(
        "/settings/models",
        json={"models": [LOCAL_QWEN, "anthropic/claude-sonnet-5-5", LOCAL_QWEN]},
    ).json()
    assert saved["default_model"] == LOCAL_QWEN
    assert [m["name"] for m in saved["models"]] == [LOCAL_QWEN, "anthropic/claude-sonnet-5-5"]
    ready = {m["name"]: m["ready"] for m in client.get("/chat/models").json()["models"]}
    # The default server ("local", http://localhost:1234) exists out of the box; no key needed.
    assert ready == {LOCAL_QWEN: True, "anthropic/claude-sonnet-5-5": False}

    client.put("/settings/keys/anthropic", json={"key": REAL_LOOKING_KEY})
    ready = {m["name"]: m["ready"] for m in client.get("/chat/models").json()["models"]}
    assert ready["anthropic/claude-sonnet-5-5"] is True


def test_settings_store_falls_back_to_env_list(session: Session) -> None:
    assert settings_store.enabled_models(session) == list(routes.get_settings().llm_models)


class _SavedMessage:
    id = 1


def test_chat_passes_key_per_call(monkeypatch: pytest.MonkeyPatch, session: Session) -> None:
    credentials.save("anthropic", REAL_LOOKING_KEY)
    assert credentials.call_kwargs("anthropic/claude-sonnet-5-5") == {"api_key": REAL_LOOKING_KEY}
    servers = {
        "local": lm_studio.Server(id="local", name="LM Studio", base_url="http://localhost:1234")
    }
    assert credentials.call_kwargs(LOCAL_QWEN, servers) == {
        "model": "lm_studio/qwen/qwen3-8b",
        "api_base": "http://localhost:1234/v1",
        # Explicit placeholder: LiteLLM must never fall back to LM_STUDIO_API_KEY from the env,
        # which would send that key to every LM Studio server, including remote ones.
        "api_key": lm_studio.NO_KEY,
        # Thinking off, so a reasoning model can't spend its whole reply on hidden reasoning.
        "reasoning_effort": "none",
        "allowed_openai_params": ["reasoning_effort"],
    }
    import os

    assert "ANTHROPIC_API_KEY" not in os.environ  # never injected into the process environment

    seen: dict[str, Any] = {}

    async def fake_agent(*_: Any, llm_kwargs: dict[str, str] | None = None, **__: Any):
        seen.update(llm_kwargs or {})
        yield AgentEvent(type="done")

    class NullConv:
        id = "00000000-0000-0000-0000-000000000000"
        title = "t"

    monkeypatch.setattr(routes, "run_agent", fake_agent)
    monkeypatch.setattr(routes.chat_store, "create_conversation", lambda *a, **k: NullConv())
    monkeypatch.setattr(routes.chat_store, "history", lambda *a, **k: [])
    monkeypatch.setattr(routes.chat_store, "add_message", lambda *a, **k: _SavedMessage())
    monkeypatch.setattr(routes, "Session", lambda *_a, **_k: _Null())
    response = TestClient(app).post("/chat", json={"message": "hi"})
    assert response.status_code == 200
    assert seen == {"api_key": REAL_LOOKING_KEY}
    assert REAL_LOOKING_KEY not in response.text


class _Null:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def get(self, *_: Any, **__: Any) -> None:
        return None

    def execute(self, *_: Any, **__: Any) -> Any:
        raise AssertionError("no DB writes expected")

    def commit(self) -> None:
        return None


# --- Model discovery (provider HTTP faked; no network) -----------------------------------------


class _FakeHttp:
    def __init__(
        self, status: int = 200, payload: dict | None = None, error: Exception | None = None
    ):
        self.status, self.payload, self.error = status, payload or {}, error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, **kwargs: Any) -> httpx.Response:
        self.calls.append({"url": url, **kwargs})
        if self.error:
            raise self.error
        return httpx.Response(self.status, json=self.payload, request=httpx.Request("GET", url))


def test_discovery_without_key_suggests_models() -> None:
    result = providers.discover("anthropic")
    assert result.source == "suggested" and not result.connected
    assert "claude-sonnet-5-5" in result.models and "API key" in result.message


def test_discovery_lists_real_models_and_sends_key_only_in_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credentials.save("anthropic", REAL_LOOKING_KEY)
    fake = _FakeHttp(payload={"data": [{"id": "claude-sonnet-5-5"}, {"id": "claude-haiku-4-5"}]})
    monkeypatch.setattr(providers.httpx, "get", fake)
    result = providers.discover("anthropic")
    assert result.connected and result.source == "provider"
    assert result.models == ["claude-sonnet-5-5", "claude-haiku-4-5"]
    assert fake.calls[0]["headers"]["x-api-key"] == REAL_LOOKING_KEY
    assert REAL_LOOKING_KEY not in result.model_dump_json()


def test_rejected_key_is_reported_without_echoing(monkeypatch: pytest.MonkeyPatch) -> None:
    credentials.save("openai", REAL_LOOKING_KEY)
    monkeypatch.setattr(providers.httpx, "get", _FakeHttp(status=401))
    result = providers.discover("openai")
    assert not result.connected and "rejected" in result.message
    assert REAL_LOOKING_KEY not in result.model_dump_json()


def test_openai_listing_keeps_chat_models_only(monkeypatch: pytest.MonkeyPatch) -> None:
    credentials.save("openai", REAL_LOOKING_KEY)
    ids = [
        "gpt-x",
        "gpt-x-audio-preview",
        "text-embedding-3-small",
        "o3-mini",
        "dall-e-3",
        "whisper-1",
    ]
    monkeypatch.setattr(
        providers.httpx, "get", _FakeHttp(payload={"data": [{"id": i} for i in ids]})
    )
    assert providers.discover("openai").models == ["gpt-x", "o3-mini"]


# --- LM Studio: any address, any number of servers, optional key per server --------------------


def _server(base_url: str = "http://localhost:1234", sid: str = "local") -> lm_studio.Server:
    return lm_studio.Server(id=sid, name="LM Studio", base_url=base_url)


class _FakeFetch:
    """Stands in for lm_studio._fetch: (status, JSON) per URL suffix, or an exception."""

    def __init__(
        self, routes: dict[str, tuple[int, object]] | None = None, error: Exception | None = None
    ):
        self.routes, self.error = routes or {}, error
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]) -> tuple[int, object]:
        self.calls.append((url, headers))
        if self.error:
            raise self.error
        for suffix, answer in self.routes.items():
            if url.endswith(suffix):
                return answer
        return 404, None


def test_lm_studio_addresses_are_normalised_and_unsafe_ones_refused() -> None:
    assert lm_studio.normalize_url("http://localhost:1234/") == "http://localhost:1234"
    assert lm_studio.normalize_url(" http://192.168.1.20:5000/v1 ") == "http://192.168.1.20:5000"
    assert (
        lm_studio.normalize_url("https://lm.example.lan/proxy/v1/")
        == "https://lm.example.lan/proxy"
    )
    assert lm_studio.normalize_url("http://[::1]:1234") == "http://[::1]:1234"
    for bad in (
        "file:///etc/passwd",
        "ftp://host:21",
        "localhost:1234",
        "http://user:pass@host:1234",
        "http://host:1234/?x=1",
        "http://host:1234/#frag",
        "http://host:99999",
        "http://host:1234/a\tb",
        "http://",
    ):
        with pytest.raises(ValueError):
            lm_studio.normalize_url(bad)


def test_lm_studio_reports_which_servers_are_local_and_encrypted() -> None:
    cases = {
        "http://localhost:1234": (True, True),
        "http://127.0.0.1:1234": (True, True),
        "http://[::1]:1234": (True, True),
        # A name, even *.localhost, can be pointed anywhere (hosts file, DNS): not trusted.
        "http://lm.localhost:1234": (False, False),
        "http://192.168.1.20:1234": (False, False),  # LAN, plain text: flagged in the panel
        "https://lm.example.lan": (False, True),
    }
    for url, expected in cases.items():
        assert (lm_studio.is_local(url), lm_studio.is_encrypted(url)) == expected, url


def test_lm_studio_offline_says_how_to_start_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lm_studio, "_fetch", _FakeFetch(error=httpx.ConnectError("refused")))
    result = lm_studio.discover(_server("http://10.0.0.5:4321"))
    assert not result.connected
    assert "10.0.0.5:4321" in result.message and "Start server" in result.message


def test_lm_studio_native_listing_reports_chat_models_and_tool_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "data": [
            {"id": "qwen/qwen3-8b", "type": "llm", "capabilities": ["tool_use"]},
            {"id": "google/gemma-3-12b", "type": "vlm", "capabilities": []},
            {"id": "text-embedding-nomic-embed-text-v1.5", "type": "embeddings"},
            {"id": "<script>alert(1)</script>", "type": "llm"},  # unsafe id: dropped
            {"id": 42, "type": "llm"},  # not a string: dropped
            "junk",
        ]
    }
    fake = _FakeFetch({"/api/v0/models": (200, payload)})
    monkeypatch.setattr(lm_studio, "_fetch", fake)
    result = lm_studio.discover(_server("http://192.168.1.20:1234"))
    assert result.connected and result.capabilities_known
    assert result.models == ["google/gemma-3-12b", "qwen/qwen3-8b"]
    assert result.tool_use == ["qwen/qwen3-8b"]
    assert fake.calls[0][0] == "http://192.168.1.20:1234/api/v0/models"


def test_lm_studio_falls_back_to_openai_listing_and_drops_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeFetch(
        {"/v1/models": (200, {"data": [{"id": "llama-3.1-8b"}, {"id": "nomic-embed-text"}]})}
    )
    monkeypatch.setattr(lm_studio, "_fetch", fake)
    result = lm_studio.discover(_server())
    assert result.connected and not result.capabilities_known
    assert result.models == ["llama-3.1-8b"] and result.tool_use == []
    assert fake.calls[-1][0] == "http://localhost:1234/v1/models"


def test_lm_studio_listing_is_bounded_and_never_follows_redirects() -> None:
    def huge(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"[" + b" " * (lm_studio.MAX_LISTING_BYTES + 10) + b"]")

    with pytest.raises(lm_studio.ListingError, match="too large"):
        lm_studio._fetch("http://lm.test/api/v0/models", {}, transport=httpx.MockTransport(huge))

    seen: list[str] = []

    def bounce(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://elsewhere.test/steal"})

    status, data = lm_studio._fetch(
        "http://lm.test/api/v0/models",
        {"Authorization": "Bearer k"},
        transport=httpx.MockTransport(bounce),
    )
    assert (status, data) == (302, None)
    assert seen == ["http://lm.test/api/v0/models"]  # the redirect target was never contacted

    def not_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>")

    with pytest.raises(lm_studio.ListingError, match="valid JSON"):
        lm_studio._fetch("http://lm.test/x", {}, transport=httpx.MockTransport(not_json))


def test_lm_studio_caps_the_number_of_models(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"data": [{"id": f"m{i}", "type": "llm"} for i in range(lm_studio.MAX_MODELS + 50)]}
    monkeypatch.setattr(lm_studio, "_fetch", _FakeFetch({"/api/v0/models": (200, payload)}))
    assert len(lm_studio.discover(_server()).models) == lm_studio.MAX_MODELS


def test_lm_studio_key_is_sent_only_as_a_header_and_never_returned(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    lm_studio.save_key("local", "lm-secret-123456")
    fake = _FakeFetch({"/api/v0/models": (401, None)})
    monkeypatch.setattr(lm_studio, "_fetch", fake)
    result = client.get("/settings/lm-studio/models", params={"server": "local"}).json()
    assert not result["connected"] and "rejected the API key" in result["message"]
    assert fake.calls[0][1] == {"Authorization": "Bearer lm-secret-123456"}
    settings = client.get("/settings").text
    assert "lm-secret-123456" not in settings and "••••3456" in settings
    target = lm_studio.resolve(LOCAL_QWEN, {"local": _server()})
    assert target is not None
    assert lm_studio.call_kwargs(target)["api_key"] == "lm-secret-123456"


def test_lm_studio_keys_must_be_header_safe(client: TestClient) -> None:
    for bad in ("has space", "tab\there", "newline\nX-Evil: 1", "nön-ascii", "x" * 301):
        response = client.put("/settings/lm-studio/servers/local/key", json={"key": bad})
        assert response.status_code == 422, bad
    with pytest.raises(ValueError):
        lm_studio.save_key("local", "bad\r\nheader")


def test_changing_a_servers_address_deletes_its_key(
    client: TestClient, memory_keyring: MemoryKeyring
) -> None:
    client.put("/settings/lm-studio/servers/local/key", json={"key": "local-token-1234"})
    renamed = client.put(
        "/settings/lm-studio/servers",
        json={"servers": [{"id": "local", "name": "Desk PC", "base_url": "http://localhost:1234"}]},
    ).json()
    assert renamed["lm_studio_servers"][0]["key_configured"]  # same address: key kept

    moved = client.put(
        "/settings/lm-studio/servers",
        json={"servers": [{"id": "local", "name": "Desk PC", "base_url": "http://10.9.9.9:1234"}]},
    ).json()
    server = moved["lm_studio_servers"][0]
    assert not server["key_configured"]  # new address: the old key never goes there
    assert not server["local"] and not server["encrypted"]
    assert all(user != "lm_studio:local" for _, user in memory_keyring.store)


def test_address_change_is_refused_if_the_old_key_cannot_be_deleted(
    client: TestClient, memory_keyring: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed: never a new address with the old key still stored."""
    client.put("/settings/lm-studio/servers/local/key", json={"key": "local-token-1234"})

    def broken(*_: object) -> None:
        raise keyring.errors.KeyringError("locked")

    monkeypatch.setattr(memory_keyring, "delete_password", broken)
    response = client.put(
        "/settings/lm-studio/servers",
        json={
            "servers": [{"id": "local", "name": "LM Studio", "base_url": "http://10.9.9.9:1234"}]
        },
    )
    assert (
        response.status_code == 503 and "server list was not changed" in response.json()["detail"]
    )
    server = client.get("/settings").json()["lm_studio_servers"][0]
    assert server["base_url"] == "http://localhost:1234" and server["key_configured"]


def test_lm_studio_servers_are_configurable_and_removal_cleans_up(
    client: TestClient, memory_keyring: MemoryKeyring
) -> None:
    saved = client.put(
        "/settings/lm-studio/servers",
        json={
            "servers": [
                {"id": "local", "name": "This PC", "base_url": "http://localhost:1235/"},
                {"name": "GPU box", "base_url": "http://192.168.1.50:1234/v1"},
            ]
        },
    ).json()
    servers = {s["name"]: s for s in saved["lm_studio_servers"]}
    assert servers["This PC"]["base_url"] == "http://localhost:1235"
    gpu = servers["GPU box"]
    assert gpu["id"] == "gpu-box" and gpu["base_url"] == "http://192.168.1.50:1234"
    assert not gpu["key_configured"]

    key = client.put("/settings/lm-studio/servers/gpu-box/key", json={"key": "box-token-9876"})
    assert key.json()["key_configured"] and key.json()["key_hint"] == "••••9876"
    gpu_model = "lm_studio/gpu-box/google/gemma-3-12b"
    client.put("/settings/models", json={"models": [gpu_model, LOCAL_QWEN]})
    ready = {m["name"]: m["ready"] for m in client.get("/chat/models").json()["models"]}
    assert ready == {gpu_model: True, LOCAL_QWEN: True}

    # Removing the GPU box drops its model and its keychain entry; the rest is kept.
    after = client.put(
        "/settings/lm-studio/servers",
        json={"servers": [{"id": "local", "name": "This PC", "base_url": "http://localhost:1235"}]},
    ).json()
    assert [s["id"] for s in after["lm_studio_servers"]] == ["local"]
    assert [m["name"] for m in after["models"]] == [LOCAL_QWEN]
    assert all(user != "lm_studio:gpu-box" for _, user in memory_keyring.store)

    bad = client.put(
        "/settings/lm-studio/servers", json={"servers": [{"name": "x", "base_url": "file:///etc"}]}
    )
    assert bad.status_code == 422
    assert client.get("/settings/lm-studio/models", params={"server": "nope"}).status_code == 404


def test_lm_studio_endpoints_are_local_only(client: TestClient) -> None:
    evil = {"Origin": "https://evil.example"}
    body = {"servers": [{"name": "x", "base_url": "http://attacker.example:1234"}]}
    assert client.put("/settings/lm-studio/servers", json=body, headers=evil).status_code == 403
    assert client.get("/settings/lm-studio/models", headers=evil).status_code == 403
    assert (
        client.put(
            "/settings/lm-studio/servers/local/key", json={"key": "abc"}, headers=evil
        ).status_code
        == 403
    )
    assert client.delete("/settings/lm-studio/servers/local/key", headers=evil).status_code == 403


def test_lm_studio_model_of_an_unknown_server_is_not_ready() -> None:
    ready, missing = credentials.is_ready("lm_studio/gone/qwen3-8b", {"local": _server()})
    assert not ready and missing == ["an LM Studio server for this model"]
    assert credentials.call_kwargs("lm_studio/gone/qwen3-8b", {"local": _server()}) == {}


def test_old_ollama_models_are_dropped_from_the_enabled_list(session: Session) -> None:
    settings_store._put(session, settings_store.MODELS_KEY, ["ollama/llama3.1", LOCAL_QWEN])
    assert settings_store.enabled_models(session) == [LOCAL_QWEN]
    settings_store._put(session, settings_store.MODELS_KEY, ["ollama/llama3.1"])
    assert settings_store.enabled_models(session) == list(routes.get_settings().llm_models)


def test_provider_endpoints_are_local_only(client: TestClient) -> None:
    assert [p["id"] for p in client.get("/settings/providers").json()] == [
        "anthropic",
        "openai",
        "lm_studio",
    ]
    evil = {"Origin": "https://evil.example"}
    assert client.get("/settings/providers/anthropic/models", headers=evil).status_code == 403
