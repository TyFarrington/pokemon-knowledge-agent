"""LM Studio servers: any number, each with its own address and optional API key.

LM Studio serves whatever models are loaded through one OpenAI-compatible server, so the app
needs no per-model integration. A user may run it on this computer (default
http://localhost:1234), on another port, or on another machine, and may run several servers with
different models. Each is configured here; its models are discovered from the server itself.

A model is enabled as `lm_studio/<server id>/<model id>`. LM Studio's own model ids can contain
a slash (`qwen/qwen3-8b`), so everything after the server id is the model. At call time it
becomes LiteLLM's `lm_studio/<model id>` with that server's address and key.

The server list (id, name, address) is non-secret and lives in user.db. A server's API key, if
it needs one, goes to the OS credential store like the cloud providers' keys: never the DB,
never the browser, never logs; only a masked hint is returned.

Security (these servers are addresses the user typed, so the app treats them as untrusted):
- Only the user's own app can change them: every settings endpoint is local-only, and the
  desktop app adds its per-launch token.
- A key is bound to the address it was saved for: changing a server's address deletes its key,
  so a changed (or tampered) address never receives the old key.
- Addresses are http(s) only, without embedded credentials, queries or fragments.
- Responses are bounded: model listings are read up to 1 MiB, redirects aren't followed, at most
  500 models are kept and only ids made of safe characters are accepted.
- A server that isn't this computer and isn't HTTPS is reported as unencrypted, because chat
  messages (and its key, if any) cross the network in plain text.
- Cloud provider keys are never sent to LM Studio servers, and LM Studio keys only ever go to
  their own server, in the Authorization header.
"""

import ipaddress
import json
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
import keyring
from keyring.errors import KeyringError, PasswordDeleteError
from pydantic import BaseModel
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.credentials import SERVICE, CredentialStoreError, mask
from app.models import AppSetting

PROVIDER = "lm_studio"
SERVERS_KEY = "lm_studio_servers"
DEFAULT_URL = "http://localhost:1234"
DEFAULT_SERVERS = [{"id": "local", "name": "LM Studio", "base_url": DEFAULT_URL}]
MAX_SERVERS = 8
MAX_LISTING_BYTES = 1024 * 1024
MAX_MODELS = 500
NO_KEY = "lm-studio"  # placeholder sent when a server needs no key (LM Studio ignores it)
TIMEOUT = httpx.Timeout(8.0, connect=4.0)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# The same characters the enabled-model list accepts (settings_store._MODEL_RE).
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:@\-][A-Za-z0-9._:@/\-]{0,159}$")
_KEY_RE = re.compile(r"^[\x21-\x7e]{1,300}$")  # printable ASCII: safe in an HTTP header
# Embedding models can't chat; LM Studio's OpenAI-style list doesn't always say which are which.
_EMBEDDING_HINTS = ("embed", "embedding", "nomic-bert", "bge-", "e5-")


class Server(BaseModel):
    id: str
    name: str
    base_url: str  # scheme://host[:port][/path], no trailing slash, no /v1


class ServerStatus(Server):
    key_configured: bool
    key_hint: str | None
    local: bool  # this computer (loopback): traffic never leaves it
    encrypted: bool  # HTTPS, or local; False = plain text across the network


class LmDiscovery(BaseModel):
    server: str
    models: list[str]
    tool_use: list[str]  # models LM Studio reports as trained for tool use (may be empty)
    capabilities_known: bool  # False when the server doesn't report capabilities at all
    connected: bool
    message: str


@dataclass(frozen=True)
class Target:
    """What one LM Studio model resolves to for a call."""

    server: Server
    model_id: str


class ListingError(RuntimeError):
    """The server's answer couldn't be used (too large, not JSON, wrong shape)."""


# --- Configuration ---------------------------------------------------------------------------


def normalize_url(raw: str) -> str:
    """Accept http(s) with any host, port and path prefix; reject credentials, queries and
    fragments. A trailing /v1 is dropped (it's added per request), as is a trailing slash."""
    url = raw.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Use an address like http://localhost:1234 or http://192.168.1.20:1234")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Leave credentials, ? and # out of the server address.")
    try:
        parts.port  # noqa: B018 - raises on an invalid port
    except ValueError as exc:
        raise ValueError("That port isn't valid.") from exc
    if len(url) > 200 or any(c.isspace() or ord(c) < 0x20 for c in url):
        raise ValueError("That server address isn't valid.")
    path = parts.path.rstrip("/").removesuffix("/v1")
    return f"{parts.scheme}://{parts.netloc}{path}"


def is_local(base_url: str) -> bool:
    """True for this computer only (localhost / loopback addresses)."""
    host = (urlsplit(base_url).hostname or "").lower()
    # Only "localhost" itself and literal loopback IPs: other names (even *.localhost) can be
    # pointed elsewhere by a hosts file or DNS, which would hide the unencrypted warning.
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_encrypted(base_url: str) -> bool:
    return urlsplit(base_url).scheme == "https" or is_local(base_url)


def servers(session: Session) -> list[Server]:
    row = session.get(AppSetting, SERVERS_KEY, populate_existing=True)
    raw = row.value if row and isinstance(row.value, list) else DEFAULT_SERVERS
    out = []
    for item in raw:
        try:
            out.append(Server(**item))
        except (TypeError, ValueError):
            continue  # a malformed stored entry is skipped, not fatal
    return out


def server_map(session: Session) -> dict[str, Server]:
    return {s.id: s for s in servers(session)}


def _new_id(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "server"
    candidate = base
    while candidate in taken:
        candidate = f"{base}-{secrets.token_hex(2)}"
    return candidate


def validate_servers(items: list[dict]) -> list[Server]:
    """Clean a server list from the UI. Entries without an id are new and get one."""
    if len(items) > MAX_SERVERS:
        raise ValueError(f"Add at most {MAX_SERVERS} LM Studio servers.")
    taken: set[str] = {str(i["id"]) for i in items if i.get("id")}
    out: list[Server] = []
    seen: set[str] = set()
    for item in items:
        name = str(item.get("name") or "").strip() or "LM Studio"
        if len(name) > 40 or any(ord(c) < 0x20 for c in name):
            raise ValueError("Keep server names to 40 plain characters.")
        sid = str(item.get("id") or "").strip()
        if not sid:
            sid = _new_id(name, taken)
            taken.add(sid)
        if not _ID_RE.match(sid) or sid in seen:
            raise ValueError("Each server needs a unique id (lowercase letters, digits, dashes).")
        seen.add(sid)
        out.append(Server(id=sid, name=name, base_url=normalize_url(str(item.get("base_url", "")))))
    return out


@dataclass(frozen=True)
class SaveResult:
    servers: list[Server]
    removed: list[str]  # servers that are gone: drop their models and keys
    readdressed: list[str]  # servers whose address changed: drop their keys


def save_servers(session: Session, items: list[dict]) -> SaveResult:
    """Replace the server list. The caller drops the models of removed servers and the keys of
    removed and readdressed ones (a key belongs to the address it was saved for)."""
    before = server_map(session)
    cleaned = validate_servers(items)
    value = [s.model_dump() for s in cleaned]
    stmt = insert(AppSetting).values(key=SERVERS_KEY, value=value)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    )
    after = {s.id: s for s in cleaned}
    return SaveResult(
        servers=cleaned,
        removed=sorted(set(before) - set(after)),
        readdressed=sorted(
            sid for sid, s in after.items() if sid in before and before[sid].base_url != s.base_url
        ),
    )


# --- Per-server API keys (optional) ------------------------------------------------------------


def _key_name(server_id: str) -> str:
    return f"{PROVIDER}:{server_id}"


def valid_key(value: str) -> bool:
    return bool(_KEY_RE.match(value))


def get_key(server_id: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, _key_name(server_id)) or None
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store couldn't be read.") from exc


def save_key(server_id: str, value: str) -> None:
    if not valid_key(value):
        raise ValueError("That key isn't valid; check what was pasted.")
    try:
        keyring.set_password(SERVICE, _key_name(server_id), value)
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store refused to save the key.") from exc


def delete_key(server_id: str) -> bool:
    try:
        keyring.delete_password(SERVICE, _key_name(server_id))
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise CredentialStoreError("The OS credential store refused to delete the key.") from exc
    return True


def status(server: Server) -> ServerStatus:
    key = get_key(server.id)
    return ServerStatus(
        **server.model_dump(),
        key_configured=key is not None,
        key_hint=mask(key) if key else None,
        local=is_local(server.base_url),
        encrypted=is_encrypted(server.base_url),
    )


# --- Models ------------------------------------------------------------------------------------


def model_name(server_id: str, model_id: str) -> str:
    return f"{PROVIDER}/{server_id}/{model_id}"


def parse(model: str) -> tuple[str, str] | None:
    """`lm_studio/<server>/<model id>` → (server id, model id); None if it isn't one."""
    parts = model.split("/", 2)
    if len(parts) != 3 or parts[0] != PROVIDER or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def resolve(model: str, known: dict[str, Server]) -> Target | None:
    parsed = parse(model)
    if parsed is None or parsed[0] not in known:
        return None
    return Target(known[parsed[0]], parsed[1])


def call_kwargs(target: Target) -> dict[str, Any]:
    """LiteLLM arguments for one call: its own model name, this server's address and key."""
    # Always an explicit key: without one LiteLLM falls back to LM_STUDIO_API_KEY from the
    # environment, which would then go to every server, including ones on other machines.
    return {
        "model": f"{PROVIDER}/{target.model_id}",
        "api_base": f"{target.server.base_url}/v1",
        "api_key": get_key(target.server.id) or NO_KEY,
        # Thinking off: with it on, a reasoning model (Qwen3.5) can spend its whole answer in
        # hidden reasoning and send no reply. Models without a thinking mode ignore it.
        # LiteLLM drops the parameter for lm_studio unless it's allowed explicitly.
        "reasoning_effort": "none",
        "allowed_openai_params": ["reasoning_effort"],
    }


def _headers(server_id: str) -> dict[str, str]:
    key = get_key(server_id)
    return {"Authorization": f"Bearer {key}"} if key else {}


def _fetch(
    url: str, headers: dict[str, str], transport: httpx.BaseTransport | None = None
) -> tuple[int, object]:
    """GET a JSON listing, without following redirects and reading at most MAX_LISTING_BYTES:
    a misbehaving server can't exhaust memory or bounce the request (and its key) elsewhere."""
    with (
        httpx.Client(timeout=TIMEOUT, follow_redirects=False, transport=transport) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        if response.status_code != 200:
            return response.status_code, None
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > MAX_LISTING_BYTES:
                raise ListingError("The server's model list was too large.")
    try:
        return 200, json.loads(body)
    except ValueError as exc:
        raise ListingError("The server's model list wasn't valid JSON.") from exc


def _entries(data: object) -> list[dict]:
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ListingError("The server's answer didn't look like a model list.")
    return [m for m in items[:MAX_MODELS] if isinstance(m, dict)]


def _safe_id(value: object) -> str | None:
    return value if isinstance(value, str) and _MODEL_ID_RE.match(value) else None


def _is_chat_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return not any(hint in lowered for hint in _EMBEDDING_HINTS)


def discover(server: Server) -> LmDiscovery:
    """Ask the server which models it can serve. LM Studio's native list (/api/v0/models) says
    which are chat models and which support tool use; any OpenAI-compatible server answers the
    standard /v1/models, which is the fallback. Generates nothing, so it costs nothing."""
    headers = _headers(server.id)
    offline = LmDiscovery(
        server=server.id,
        models=[],
        tool_use=[],
        capabilities_known=False,
        connected=False,
        message="",
    )
    rejected = f"{server.name} rejected the API key. Check it and save again."
    try:
        status_code, data = _fetch(f"{server.base_url}/api/v0/models", headers)
        if status_code in (401, 403):
            return offline.model_copy(update={"message": rejected})
        if status_code == 200:
            chat = [m for m in _entries(data) if m.get("type") in ("llm", "vlm")]
            models = sorted({i for m in chat if (i := _safe_id(m.get("id")))})
            tools = sorted(
                i
                for m in chat
                if (i := _safe_id(m.get("id")))
                and isinstance(m.get("capabilities"), list)
                and "tool_use" in m["capabilities"]
            )
            return _found(server, models, tools, capabilities_known=True)
        status_code, data = _fetch(f"{server.base_url}/v1/models", headers)
        if status_code in (401, 403):
            return offline.model_copy(update={"message": rejected})
        if status_code != 200:
            return offline.model_copy(
                update={"message": f"{server.name} answered {status_code} when listing models."}
            )
        ids = {i for m in _entries(data) if (i := _safe_id(m.get("id")))}
        return _found(server, sorted(i for i in ids if _is_chat_model(i)), [], False)
    except ListingError as exc:
        return offline.model_copy(update={"message": f"{server.name}: {exc}"})
    except httpx.HTTPError:
        return offline.model_copy(
            update={
                "message": f"Couldn't reach {server.name} at {server.base_url}. Is LM Studio's "
                "server running (Developer tab → Start server)?"
            }
        )


def _found(
    server: Server, models: list[str], tools: list[str], capabilities_known: bool
) -> LmDiscovery:
    message = (
        f"Connected. {len(models)} model(s) available."
        if models
        else "Connected, but no chat models are downloaded. Download one in LM Studio first."
    )
    return LmDiscovery(
        server=server.id,
        models=models,
        tool_use=tools,
        capabilities_known=capabilities_known,
        connected=True,
        message=message,
    )
