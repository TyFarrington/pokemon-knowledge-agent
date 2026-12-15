# Original rip (left) next to our posed, idle-baked copy (right), front view at frame 1.
import bpy

ROOT = r"__ROOT__/.cache/pokemon3d"
DEX = "__ID__"
VIEW = "__VIEW__"
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
for side, path in ((-1, f"{ROOT}/originals/{DEX}.glb"), (1, f"{ROOT}/posed/{DEX}.glb")):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in new if o.parent is None]
    meshes = [o for o in new if o.type == "MESH"]
    width = max(o.dimensions.z * o.matrix_world.to_scale().z for o in meshes) or max(max(o.dimensions) for o in meshes)
    k = 2.0 / width  # normalise huge rips (Hitmonlee is ~250 units) so the viewport shows them
    for o in roots:
        o.scale = o.scale * k
        o.location = o.location * k
        if VIEW in ("RIGHT", "LEFT"):
            o.location.y += side * 1.4 * (1 if VIEW == "LEFT" else -1)  # side by side in a side view
        else:
            o.location.x += side * 1.2
    for o in new:
        if o.type == "ARMATURE":
            o.hide_set(True)
        if o.name.startswith("Icosphere"):
            o.hide_set(True)
bpy.context.scene.frame_set(1)
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = False
        area.spaces[0].clip_start, area.spaces[0].clip_end = 0.01, 100000.0
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type=VIEW)
            bpy.ops.object.select_all(action='DESELECT')
            for o in bpy.data.objects:
                if o.type == 'MESH' and o.visible_get():
                    o.select_set(True)
            bpy.ops.view3d.view_selected()
