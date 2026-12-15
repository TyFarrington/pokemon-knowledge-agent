"""Model discovery per provider (Langflow-style): list what the account/server can actually use.

Listing models doubles as a free credential check: it needs a valid key but spends no tokens.
Keys go only into the outgoing request header; they're never logged or returned.
"""

from typing import Literal

import httpx
from pydantic import BaseModel

from app import credentials

ProviderId = Literal["anthropic", "openai", "lm_studio"]
KeyedProvider = Literal["anthropic", "openai"]
TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Shown when the provider can't be asked yet (no key / server offline).
SUGGESTED: dict[str, list[str]] = {
    "anthropic": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-4-5-20251001"],
    "openai": [],
}
# OpenAI lists every model family; keep chat-capable ones.
_OPENAI_CHAT_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
_OPENAI_EXCLUDE = ("audio", "realtime", "tts", "transcribe", "image", "search", "embedding")


class ProviderInfo(BaseModel):
    id: ProviderId
    label: str
    kind: Literal["api_key", "local"]
    description: str
    key_url: str | None  # where to get a key


PROVIDERS: list[ProviderInfo] = [
    ProviderInfo(
        id="anthropic",
        label="Anthropic",
        kind="api_key",
        description="Claude models. Strong at choosing and chaining tools.",
        key_url="https://console.anthropic.com/settings/keys",
    ),
    ProviderInfo(
        id="openai",
        label="OpenAI",
        kind="api_key",
        description="GPT models with function calling.",
        key_url="https://platform.openai.com/api-keys",
    ),
    ProviderInfo(
        id="lm_studio",
        label="LM Studio",
        kind="local",
        description="Any model you load in LM Studio, on this computer or another one. Free and "
        "private; pick models marked for tool use, since the agent works by calling tools.",
        key_url=None,
    ),
]


class Discovery(BaseModel):
    provider: KeyedProvider
    models: list[str]
    source: Literal["provider", "suggested"]
    connected: bool
    message: str


class DiscoveryError(RuntimeError):
    pass


def _list_anthropic(key: str) -> list[str]:
    response = httpx.get(
        "https://api.anthropic.com/v1/models",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        params={"limit": 100},
        timeout=TIMEOUT,
    )
    _raise_for(response, "Anthropic")
    return [m["id"] for m in response.json().get("data", [])]


def _list_openai(key: str) -> list[str]:
    response = httpx.get(
        "https://api.openai.com/v1/models",
        headers={"Authorization": f"Bearer {key}"},
        timeout=TIMEOUT,
    )
    _raise_for(response, "OpenAI")
    ids = [m["id"] for m in response.json().get("data", [])]
    return sorted(
        i
        for i in ids
        if i.startswith(_OPENAI_CHAT_PREFIXES) and not any(x in i for x in _OPENAI_EXCLUDE)
    )


def _raise_for(response: httpx.Response, label: str) -> None:
    if response.status_code in (401, 403):
        raise DiscoveryError(f"{label} rejected the API key. Check it and save again.")
    if response.status_code >= 400:
        raise DiscoveryError(f"{label} answered {response.status_code} when listing models.")


def discover(provider: KeyedProvider) -> Discovery:
    """Cloud providers only; LM Studio servers are discovered one by one (app/lm_studio.py)."""
    suggested = Discovery(
        provider=provider,
        models=SUGGESTED[provider],
        source="suggested",
        connected=False,
        message="",
    )
    try:
        found = credentials.resolve(provider)
        if found is None:
            return suggested.model_copy(update={"message": "Add an API key to see your models."})
        lister = _list_anthropic if provider == "anthropic" else _list_openai
        models = lister(found.value)
        return Discovery(
            provider=provider,
            models=models,
            source="provider",
            connected=True,
            message=f"Connected. {len(models)} model(s) available to this key.",
        )
    except DiscoveryError as exc:
        return suggested.model_copy(update={"message": str(exc)})
    except httpx.HTTPError:
        return suggested.model_copy(
            update={"message": f"Couldn't reach {provider.title()}. Check your connection."}
        )
