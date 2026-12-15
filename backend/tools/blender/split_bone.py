"""Split one bone of a game rig into a chain in the open Blender (see split_bone_blender.py) and
screenshot it from the side:
    python tools/blender/split_bone.py 146 Tail 4 [--export]   ->  tools/blender/out/split_146.png
--export also writes assets/rigged/<id>.glb. Moltres: 146 Tail 4 (its tail was one rigid bone)."""

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

ap = argparse.ArgumentParser()
ap.add_argument("dex", type=int)
ap.add_argument("bone")
ap.add_argument("count", type=int)
ap.add_argument("--export", action="store_true")
ap.add_argument("--view", default="RIGHT")
a = ap.parse_args()

code = (
    (HERE / "split_bone_blender.py")
    .read_text(encoding="utf-8")
    .replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__DEX__", str(a.dex))
    .replace("__BONE__", a.bone)
    .replace("__COUNT__", str(a.count))
    .replace("__EXPORT__", str(a.export))
    .replace("__VIEW__", a.view)
)
r = bmcp.call("execute_code", {"code": code})
if r.get("status") != "success":
    sys.exit(str(r)[:3000])
print(r["result"]["result"].strip().splitlines()[-1])
(HERE / "out").mkdir(exist_ok=True)
shot = HERE / "out" / f"split_{a.dex}.png"
bmcp.call(
    "get_viewport_screenshot", {"max_size": 900, "filepath": shot.as_posix(), "format": "png"}
)
print(shot)
