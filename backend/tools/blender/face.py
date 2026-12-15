"""Face close-up in the open Blender: full front view at high resolution, cropped to the head.
python tools/blender/face.py <glb path> [hide,materials]  ->  tools/blender/out/face.png"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

path = sys.argv[1]
hide = [m for m in (sys.argv[2].split(",") if len(sys.argv) > 2 else []) if m]
code = f'''
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"{path}")
for o in bpy.data.objects:
    if o.name.startswith("Icosphere") or o.type == "ARMATURE":
        o.hide_set(True)
    if o.type == "MESH" and o.active_material and o.active_material.name.split(".")[0] in {hide!r}:
        o.hide_set(True)
bpy.context.scene.frame_set(1)
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = False
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="FRONT")
            bpy.ops.view3d.view_all()
'''
bmcp.call("execute_code", {"code": code})
(HERE / "out").mkdir(exist_ok=True)
shot = HERE / "out" / "face_full.png"
bmcp.call(
    "get_viewport_screenshot", {"max_size": 1800, "filepath": shot.as_posix(), "format": "png"}
)
im = Image.open(shot).convert("RGB")
a = np.asarray(im).astype(int)
ys, xs = np.nonzero(np.abs(a - a[0, 0]).sum(2) > 30)
top, bottom = ys.min(), ys.max()
cx = int(np.median(xs))
h = int((bottom - top) * 0.42)
im.crop((cx - h, top - 10, cx + h, top + h)).resize((700, int(700 * (h + 10) / (2 * h)))).save(
    HERE / "out" / "face.png"
)
print(HERE / "out" / "face.png")
