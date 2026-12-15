"""A baked model's animation at several frames in the open Blender, front view, as one sheet:
python tools/blender/frames.py 42 0,8,15,22 [FRONT] [posed|originals]  ->  out/frames_42.png"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bmcp

dex, frames = sys.argv[1], [int(f) for f in sys.argv[2].split(",")]
view = sys.argv[3] if len(sys.argv) > 3 else "FRONT"
kind = sys.argv[4] if len(sys.argv) > 4 else "posed"
path = (HERE.parents[1] / ".cache" / "pokemon3d" / kind / f"{dex}.glb").as_posix()
load = f'''
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
# Clips outlive their objects: an "idle" left from an earlier model would be picked below and
# move nothing here (its bones aren't in this rig), so the model looks frozen.
for a in list(bpy.data.actions):
    bpy.data.actions.remove(a)
bpy.ops.import_scene.gltf(filepath=r"{path}")
arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
if arm and arm.animation_data and bpy.data.actions:
    idle = next((a for a in bpy.data.actions if a.name.lower().startswith("idle")), None)
    if idle:
        arm.animation_data.action = idle
for o in bpy.data.objects:
    if o.name.startswith("Icosphere") or o.type == "ARMATURE":
        o.hide_set(True)
# Centre and scale to ~2 units: some rips sit far from the origin or are huge, and the
# viewport screenshot comes out empty for them.
from mathutils import Vector
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.visible_get()]
pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
lo = Vector([min(p[i] for p in pts) for i in range(3)])
hi = Vector([max(p[i] for p in pts) for i in range(3)])
k = 2.0 / max(hi - lo)
holder = bpy.data.objects.new("holder", None)  # animated nodes keep their own keyframes
bpy.context.scene.collection.objects.link(holder)
for o in [o for o in bpy.data.objects if o.parent is None and o is not holder]:
    o.parent = holder
holder.scale = (k, k, k)
holder.location = -(lo + hi) / 2 * k
'''
bmcp.call("execute_code", {"code": load})
tiles = []
for f in frames:
    show = f'''
import bpy
bpy.context.scene.frame_set({f})
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = False
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="{view}")
            bpy.ops.view3d.view_all()
'''
    bmcp.call("execute_code", {"code": show})
    shot = HERE / "out" / f"frame_{f}.png"
    bmcp.call(
        "get_viewport_screenshot", {"max_size": 900, "filepath": shot.as_posix(), "format": "png"}
    )
    tiles.append(Image.open(shot).convert("RGB"))
# Crop all frames to the union of what moves, so they line up.
boxes = []
for t in tiles:
    a = np.asarray(t).astype(int)
    ys, xs = np.nonzero(np.abs(a - a[0, 0]).sum(2) > 30)
    boxes.append((xs.min(), ys.min(), xs.max(), ys.max()))
box = (
    min(b[0] for b in boxes) - 8,
    min(b[1] for b in boxes) - 8,
    max(b[2] for b in boxes) + 8,
    max(b[3] for b in boxes) + 8,
)
tiles = [t.crop(box) for t in tiles]
sheet = Image.new(
    "RGB", (sum(t.width for t in tiles) + 6 * len(tiles), tiles[0].height), (30, 30, 30)
)
x = 0
for t in tiles:
    sheet.paste(t, (x, 0))
    x += t.width + 6
out = HERE / "out" / f"frames_{dex}.png"
sheet.save(out)
print(out)
