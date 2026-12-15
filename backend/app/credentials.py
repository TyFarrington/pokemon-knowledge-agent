"""LLM provider API keys: stored in the OS credential store, never in files, the DB, or the browser.

Lookup order per provider: the environment / .env (explicit override, e.g. for CI) first, then
the OS keychain (Windows Credential Manager, macOS Keychain, Secret Service). Keys are read at
call time and passed to that single LLM call; they are never written into os.environ, logged,
or returned to clients (only a masked hint is).
"""

import os
from dataclasses import dataclass
from typing import Any, Literal

import keyring
from keyring.errors import KeyringError, PasswordDeleteError
from pydantic import BaseModel

SERVICE = "pokemon-knowledge-agent"

KeyProvider = Literal["anthropic", "openai"]
KEY_PROVIDERS: dict[KeyProvider, tuple[str, str]] = {
    # provider id: (display label, environment variable)
    "anthropic": ("Anthropic (Claude)", "ANTHROPIC_API_KEY"),
    "openai": ("OpenAI", "OPENAI_API_KEY"),
}
Source = Literal["environment", "keychain"]


class CredentialStoreError(RuntimeError):
    """The OS credential store is unavailable or refused the operation."""


@dataclass(frozen=True)
class ResolvedKey:
    value: str
    source: Source


class KeyStatus(BaseModel):
    provider: KeyProvider
    label: str
    env_var: str
    configured: bool
    source: Source | None
    hint: str | None  # "••••abcd": enough to recognise a key, useless to an attacker


def mask(value: str) -> str:
    return f"••••{value[-4:]}" if len(value) >= 8 else "••••"


def resolve(provider: KeyProvider) -> ResolvedKey | None:
    env_value = os.environ.get(KEY_PROVIDERS[provider][1], "").strip()
    if env_value:
        return ResolvedKey(env_value, "environment")
    try:
        stored = keyring.get_password(SERVICE, provider)
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store couldn't be read.") from exc
    return ResolvedKey(stored, "keychain") if stored else None


def status(provider: KeyProvider) -> KeyStatus:
    label, env_var = KEY_PROVIDERS[provider]
    found = resolve(provider)
    return KeyStatus(
        provider=provider,
        label=label,
        env_var=env_var,
        configured=found is not None,
        source=found.source if found else None,
        hint=mask(found.value) if found else None,
    )


def save(provider: KeyProvider, value: str) -> None:
    try:
        keyring.set_password(SERVICE, provider, value)
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store refused to save the key.") from exc


def delete(provider: KeyProvider) -> bool:
    """Remove the keychain copy. Returns False if there was none (env overrides are untouched)."""
    try:
        keyring.delete_password(SERVICE, provider)
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store refused to delete the key.") from exc
    return True


def provider_of(model: str) -> str:
    return model.split("/", 1)[0]


def call_kwargs(model: str, lm_servers: "dict[str, Any] | None" = None) -> dict[str, Any]:
    """Per-call LiteLLM arguments for `model`: its key, or for LM Studio its server's address,
    optional key and LiteLLM model name. Empty if the provider needs none or has none."""
    from app import lm_studio  # local import: lm_studio uses this module's keychain helpers

    provider = provider_of(model)
    if provider == lm_studio.PROVIDER:
        target = lm_studio.resolve(model, lm_servers or {})
        return lm_studio.call_kwargs(target) if target else {}
    if provider in KEY_PROVIDERS:
        found = resolve(provider)  # type: ignore[arg-type]
        return {"api_key": found.value} if found else {}
    return {}


def is_ready(model: str, lm_servers: "dict[str, Any] | None" = None) -> tuple[bool, list[str]]:
    """(ready, what's missing). An LM Studio model needs its server configured; a key only if
    that server requires one, which only the server can tell (at discovery or call time)."""
    from app import lm_studio

    provider = provider_of(model)
    if provider == lm_studio.PROVIDER:
        if lm_studio.resolve(model, lm_servers or {}) is None:
            return False, ["an LM Studio server for this model"]
        return True, []
    if provider not in KEY_PROVIDERS:
        return False, [f"{provider.upper()}_API_KEY"]
    try:
        found = resolve(provider)  # type: ignore[arg-type]
    except CredentialStoreError:
        found = None
    return (True, []) if found else (False, [KEY_PROVIDERS[provider][1]])  # type: ignore[index]
