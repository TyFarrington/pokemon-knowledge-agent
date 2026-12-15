"""Split a model's gas into separate puffs in the open Blender (see gas_blender.py):
python tools/blender/gas.py 109 PaletteMaterial002   ->  assets/rigged/109.glb"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex, mat = sys.argv[1], sys.argv[2]
code = (HERE / "gas_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", dex)
    .replace("__MAT__", mat)
)
r = bmcp.call("execute_code", {"code": code})
print(
    r["result"]["result"].strip().splitlines()[-1]
    if r.get("status") == "success"
    else str(r)[:1500]
)
