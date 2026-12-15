"""The desktop proxy's route allowlist (desktop/src/api-allowlist.json, threat-model F2) must cover
every backend route exactly once, as exposed or not, so a new route can't be shipped without a
decision about whether the desktop window may call it. Unknown routes would be 404 in the app."""

import json
from pathlib import Path

from starlette.routing import Mount

from app.main import app

ALLOWLIST = Path(__file__).resolve().parents[2] / "desktop" / "src" / "api-allowlist.json"


def _backend_routes() -> set[str]:
    paths = app.openapi()["paths"]
    return {f"{method.upper()} {path}" for path, ops in paths.items() for method in ops}


def test_every_backend_route_is_either_exposed_or_explicitly_not() -> None:
    listed = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    exposed, hidden = set(listed["exposed"]), set(listed["not_exposed"])
    assert not exposed & hidden, f"listed twice: {sorted(exposed & hidden)}"
    routes = _backend_routes()
    unlisted = routes - exposed - hidden
    assert not unlisted, (
        f"new backend routes {sorted(unlisted)}: add each to desktop/src/api-allowlist.json, "
        "under 'exposed' if the desktop UI calls it, otherwise 'not_exposed'"
    )
    stale = (exposed | hidden) - routes
    assert not stale, f"routes that no longer exist: {sorted(stale)}"


def test_each_static_prefix_is_a_real_mount() -> None:
    listed = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    mounts = {r.path for r in app.routes if isinstance(r, Mount)}
    for entry in listed["static_prefixes"]:
        method, prefix = entry.split(" ")
        assert method == "GET" and prefix.rstrip("/") in mounts, entry
