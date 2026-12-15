"""Clean a see-through / caved-in rip in the open Blender (see cleanup_blender.py):
python tools/blender/cleanup.py 83 material,LIris   ->  assets/rigged/83.glb"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex = int(sys.argv[1])
overlays = [m for m in (sys.argv[2].split(",") if len(sys.argv) > 2 else []) if m]
code = (HERE / "cleanup_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", str(dex))
    .replace("__OVERLAYS__", json.dumps(overlays))
)
r = bmcp.call("execute_code", {"code": code})
print(
    r["result"]["result"].strip().splitlines()[-1]
    if r.get("status") == "success"
    else str(r)[:1500]
)
