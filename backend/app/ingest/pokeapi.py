import json
from pathlib import Path
from typing import Any, Self

import httpx

BASE_URL = "https://pokeapi.co/api/v2"
CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache" / "pokeapi"


class PokeApiClient:
    """Thin PokéAPI client with an on-disk JSON cache, so re-runs are offline and deterministic."""

    def __init__(self, cache_dir: Path = CACHE_DIR, timeout: float = 20.0) -> None:
        self.cache_dir = cache_dir
        self._http = httpx.Client(base_url=BASE_URL, timeout=timeout, follow_redirects=True)

    def get(self, resource: str, ident: int) -> dict[str, Any]:
        path = self.cache_dir / resource / f"{ident}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        response = self._http.get(f"/{resource}/{ident}/")
        response.raise_for_status()
        data = response.json()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return data

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
