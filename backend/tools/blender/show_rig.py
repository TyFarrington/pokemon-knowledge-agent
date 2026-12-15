"""Show a re-rigged model with its bones in the open Blender and save a screenshot:
python tools/blender/show_rig.py 77 [RIGHT]  ->  tools/blender/out/rig_77.png"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex, view = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "FRONT")
code = (HERE / "show_rig_blender.py").read_text(encoding="utf-8")
code = (
    code.replace("__ROOT__", HERE.parents[1].as_posix())
    .replace("__ID__", dex)
    .replace("__VIEW__", view)
)
bmcp.call("execute_code", {"code": code})
(HERE / "out").mkdir(exist_ok=True)
shot = (HERE / "out" / f"rig_{dex}.png").as_posix()
bmcp.call("get_viewport_screenshot", {"max_size": 800, "filepath": shot, "format": "png"})
print(shot)
