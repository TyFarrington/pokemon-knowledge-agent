"""Pose Kangaskhan's baby in the open Blender (see pouch_blender.py) and screenshot front + side:
python tools/blender/pouch.py --shift 0,0.12,-1.8 --tuck 75 --lean 12 --arms 60 [--export]
-> tools/blender/out/pouch.png ; --export also writes assets/rigged/115.glb"""

import argparse
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

ap = argparse.ArgumentParser()
ap.add_argument("--shift", default="0,0.12,-1.8")
ap.add_argument("--tuck", type=float, default=75)
ap.add_argument("--lean", type=float, default=12)
ap.add_argument("--arms", type=float, default=60)
ap.add_argument("--export", action="store_true")
a = ap.parse_args()

template = (HERE / "pouch_blender.py").read_text(encoding="utf-8")
template = (
    template.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__SHIFT__", f"({a.shift})")
    .replace("__TUCK__", str(a.tuck))
    .replace("__LEAN__", str(a.lean))
    .replace("__ARMS__", str(a.arms))
)
(HERE / "out").mkdir(exist_ok=True)
tiles = []
for i, view in enumerate(("FRONT", "RIGHT")):
    export = a.export and i == 0
    r = bmcp.call(
        "execute_code",
        {"code": template.replace("__VIEW__", view).replace("__EXPORT__", str(export))},
    )
    if r.get("status") != "success":
        sys.exit(str(r)[:2000])
    shot = HERE / "out" / f"pouch_{view}.png"
    bmcp.call(
        "get_viewport_screenshot", {"max_size": 800, "filepath": shot.as_posix(), "format": "png"}
    )
    tiles.append(Image.open(shot).convert("RGB").crop((180, 90, 620, 410)))
sheet = Image.new("RGB", (880, 320))
for i, t in enumerate(tiles):
    sheet.paste(t, (440 * i, 0))
sheet.save(HERE / "out" / "pouch.png")
print(HERE / "out" / "pouch.png")
