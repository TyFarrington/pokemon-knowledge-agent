"""Fix a generated model's bad eye in the open Blender (see mirror_eye_blender.py):
python tools/blender/mirror_eye.py 863   ->  assets/models/863.glb"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

CFG = {  # positions as fractions of the model's bounds (x, depth, height)
    863: {"good_eye": [0.49, 0.03, 0.71], "mid_x": 0.58, "patch_r": 0.1},
}
dex = int(sys.argv[1])
code = (HERE / "mirror_eye_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", str(dex))
    .replace("__CFG__", json.dumps(CFG[dex]))
)
r = bmcp.call("execute_code", {"code": code})
print(
    r["result"]["result"].strip().splitlines()[-1]
    if r.get("status") == "success"
    else str(r)[-800:]
)
