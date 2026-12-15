# Close-up of a model's face in the open Blender: frame the top __FRAC__ of the model from the
# front. __HIDE__ is a list of material names to hide (to see what is behind them).
import bpy
from mathutils import Vector
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"__PATH__")
hide = __HIDE__
for o in bpy.data.objects:
    if o.name.startswith("Icosphere") or o.type == "ARMATURE":
        o.hide_set(True)
    if o.type == "MESH" and o.active_material and o.active_material.name.split(".")[0] in hide:
        o.hide_set(True)
bpy.context.scene.frame_set(1)
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.visible_get()]
pts = [o.matrix_world @ v.co for o in meshes for v in o.data.vertices]
zs = [p.z for p in pts]
lo, hi = min(zs), max(zs)
top = [p for p in pts if p.z > hi - __FRAC__ * (hi - lo)]
c = sum(top, Vector()) / len(top)
bpy.ops.object.select_all(action="DESELECT")
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        sp = area.spaces[0]
        sp.shading.type = "MATERIAL"
        sp.overlay.show_overlays = False
        sp.clip_start = 0.001
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="FRONT")
        sp.region_3d.view_location = c
        sp.region_3d.view_distance = (hi - lo) * __FRAC__ * 1.6
