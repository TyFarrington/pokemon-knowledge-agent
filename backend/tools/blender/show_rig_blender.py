# Show one re-rigged model with its bones on top, from a chosen side (for review in Blender).
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"__ROOT__/assets/rigged/__ID__.glb")
for o in list(bpy.data.objects):
    if o.name.startswith("Icosphere"):
        o.hide_set(True)
    if o.type == "ARMATURE":
        o.show_in_front = True
        o.data.display_type = "STICK"
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = True
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type="__VIEW__")
            bpy.ops.view3d.view_all()
