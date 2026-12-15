"""Smooth and repaint surface dents on a generated model in the open Blender (belly_blender.py):
python tools/blender/belly.py 863   ->  assets/models/863.glb"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

CFG = {  # Perrserker: the circle in the middle of the belly and one on each hip
    863: {
        "spots": [[0.587, 0.267, 0.262], [0.716, 0.32, 0.17], [0.42, 0.34, 0.19]],
        "radius": 0.1,
        "depth": 0.008,
        "paint_radius": 0.09,
        "body_rgb": [0.73, 0.62, 0.55],
        "clean_z": [0.15, 0.35],
    },
}
dex = int(sys.argv[1])
code = (HERE / "belly_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", str(dex))
    .replace("__CFG__", json.dumps(CFG[dex]))
)
r = bmcp.call("execute_code", {"code": code}, timeout=900)
print(
    r["result"]["result"].strip().splitlines()[-1]
    if r.get("status") == "success"
    else str(r)[-800:]
)
