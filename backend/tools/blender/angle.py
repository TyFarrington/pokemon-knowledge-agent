"""Original rip and baked model side by side from an orbit angle, cropped to the top (head):
python tools/blender/angle.py 83 [yaw_degrees] [top_fraction]  ->  out/angle_83.png"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex = sys.argv[1]
yaw = float(sys.argv[2]) if len(sys.argv) > 2 else 35.0
frac = float(sys.argv[3]) if len(sys.argv) > 3 else 0.45
root = (HERE.parents[1] / ".cache" / "pokemon3d").as_posix()
tiles = []
for kind in ("originals", "posed"):
    code = f'''
import bpy, math
from mathutils import Euler
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"{root}/{kind}/{dex}.glb")
for o in bpy.data.objects:
    if o.name.startswith("Icosphere") or o.type == "ARMATURE":
        o.hide_set(True)
bpy.context.scene.frame_set(1)
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        sp = area.spaces[0]
        sp.shading.type = "MATERIAL"
        sp.overlay.show_overlays = False
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="FRONT")
        sp.region_3d.view_rotation = Euler((math.radians(85), 0, math.radians({yaw})), "XYZ").to_quaternion()
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_all()
'''
    bmcp.call("execute_code", {"code": code})
    shot = HERE / "out" / f"angle_{kind}.png"
    bmcp.call(
        "get_viewport_screenshot", {"max_size": 1600, "filepath": shot.as_posix(), "format": "png"}
    )
    im = Image.open(shot).convert("RGB")
    a = np.asarray(im).astype(int)
    ys, xs = np.nonzero(np.abs(a - a[0, 0]).sum(2) > 30)
    top, bottom, left, right = ys.min(), ys.max(), xs.min(), xs.max()
    tiles.append(im.crop((left, top, right, top + int((bottom - top) * frac))))
h = 420
tiles = [t.resize((int(t.width * h / t.height), h)) for t in tiles]
sheet = Image.new("RGB", (sum(t.width for t in tiles) + 10, h), (30, 30, 30))
sheet.paste(tiles[0], (0, 0))
sheet.paste(tiles[1], (tiles[0].width + 10, 0))
out = HERE / "out" / f"angle_{dex}.png"
sheet.save(out)
print(out)
