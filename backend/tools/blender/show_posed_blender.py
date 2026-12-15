# Load one baked model (posed copy, frame 1) in the open Blender, from __VIEW__.
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"__ROOT__/.cache/pokemon3d/posed/__ID__.glb")
for o in bpy.data.objects:
    if o.name.startswith("Icosphere"):
        o.hide_set(True)
bpy.context.scene.frame_set(1)
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = False
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="__VIEW__")
            bpy.ops.view3d.view_all()
