"""Which game-rigged models' idles change between the last commit's rig.py and the working copy.
Run from backend/ before baking, to catch changes leaking into models that were already fine:
    PYTHONPATH=. uv run python tools/blender/idle_diff.py
"""

import dataclasses
import importlib.util
import subprocess
import sys
from pathlib import Path

from pygltflib import GLTF2

from app.ingest import models3d as m
from app.ingest import rig as new
from app.ingest.pokeapi import PokeApiClient

OUT = Path(__file__).resolve().parent / "out"


def committed_rig():
    OUT.mkdir(exist_ok=True)
    path = OUT / "rig_committed.py"
    path.write_text(
        subprocess.run(
            ["git", "show", "HEAD:backend/app/ingest/rig.py"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout,
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("rig_committed", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def signature(waves) -> list:
    return [
        tuple(
            round(v, 2) if isinstance(v, float) else v
            for v in dataclasses.astuple(w)
            if not isinstance(v, tuple)
        )
        for w in waves
    ]


def main() -> None:
    old, client = committed_rig(), PokeApiClient()
    for path in sorted(
        (m.CACHE_FILE.parent / "originals").glob("*.glb"), key=lambda p: (len(p.stem), p.stem)
    ):
        if not path.stem.isdigit():
            continue
        dex = int(path.stem)
        a, b = GLTF2().load(str(path)), GLTF2().load(str(path))
        if not a.skins:
            continue
        style = m.limb_style(
            dex, (client.get("pokemon-species", dex).get("shape") or {}).get("name")
        )
        flowing = dex in getattr(m, "FLOWING", set())
        stiff = getattr(m, "STIFF_CHAINS", {}).get(dex, frozenset())
        wings = getattr(m, "WING_CHAINS", {}).get(dex, frozenset())
        tails = getattr(m, "TAIL_STYLE", {}).get(dex, "")
        shape = (client.get("pokemon-species", dex).get("shape") or {}).get("name")
        flap = getattr(m, "FLAP", {}).get(dex, "up" if shape == "wings" else "")
        w_old, w_new = (
            old.idle_waves(a, style),
            new.idle_waves(b, style, flowing, stiff, wings, tails, flap),
        )
        moved = [
            a.nodes[j].name
            for j in set(w_old) | set(w_new)
            if signature(w_old.get(j, [])) != signature(w_new.get(j, []))
        ]
        rest = [
            a.nodes[i].name
            for i in range(len(a.nodes))
            if a.nodes[i].rotation != b.nodes[i].rotation
        ]
        if moved or rest:
            print(dex, style, f"{len(moved)} bones", sorted(moved)[:6], "rest:", rest[:4])


if __name__ == "__main__":
    sys.exit(main())
