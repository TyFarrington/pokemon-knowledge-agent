"""Baked model in the open Blender from several views, as one sheet:
python tools/blender/show_posed.py 115 FRONT,RIGHT  ->  tools/blender/out/posed_115.png"""

import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex, views = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "FRONT,RIGHT").split(",")
template = (
    (HERE / "show_posed_blender.py")
    .read_text(encoding="utf-8")
    .replace("__ROOT__", HERE.parents[1].as_posix())
)
(HERE / "out").mkdir(exist_ok=True)
tiles = []
for view in views:
    bmcp.call("execute_code", {"code": template.replace("__ID__", dex).replace("__VIEW__", view)})
    shot = HERE / "out" / f"posed_{dex}_{view}.png"
    bmcp.call(
        "get_viewport_screenshot", {"max_size": 800, "filepath": shot.as_posix(), "format": "png"}
    )
    tiles.append(Image.open(shot).convert("RGB").crop((180, 90, 620, 410)))
sheet = Image.new("RGB", (440 * len(tiles), 320))
for i, t in enumerate(tiles):
    sheet.paste(t, (440 * i, 0))
out = HERE / "out" / f"posed_{dex}.png"
sheet.save(out)
print(out)
