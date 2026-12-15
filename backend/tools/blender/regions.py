"""Cut a model into solid parts by region in the open Blender (see regions_blender.py):
    python tools/blender/regions.py 865 [--force]  ->  assets/rigged/865.glb
Regions per model live in REGIONS below (fractions of width x / height z)."""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp
import traits

REGIONS = {
    865: [  # Sirfetch'd: leek sword + its arm (viewer's left), leaf shield + arm, two feet
        {"name": "Sword", "x": [0.0, 0.30], "z": [0.0, 1.0], "pivot": [0.30, 0.34]},
        {"name": "Shield", "x": [0.72, 1.0], "z": [0.0, 1.0], "pivot": [0.72, 0.30]},
        {"name": "FootL", "x": [0.30, 0.44], "z": [0.0, 0.07], "pivot": [0.37, 0.07]},
        {"name": "FootR", "x": [0.44, 0.62], "z": [0.0, 0.07], "pivot": [0.51, 0.07]},
    ],
}

ap = argparse.ArgumentParser()
ap.add_argument("dex", type=int)
ap.add_argument("--force", action="store_true")
a = ap.parse_args()
traits.check_unlocked([a.dex], a.force) if hasattr(traits, "check_unlocked") else None
code = (HERE / "regions_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", str(a.dex))
    .replace("__REGIONS__", json.dumps(REGIONS[a.dex]))
)
r = bmcp.call("execute_code", {"code": code})
print(
    r["result"]["result"].strip().splitlines()[-1]
    if r.get("status") == "success"
    else str(r)[:1500]
)
