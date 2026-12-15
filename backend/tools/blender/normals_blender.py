# Fix inverted faces on a model in the open Blender: recalculate the named mesh's face normals
# to point outward, report how many flipped, and (with EXPORT) save it with its skeleton to
# assets/rigged/<id>.glb. Sent by normals.py.
import bmesh
import bpy

ROOT, DEX, MAT, EXPORT = r"__ROOT__", __ID__, "__MAT__", __EXPORT__
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
flipped = 0
for o in bpy.data.objects:
    if o.type != "MESH" or not o.active_material or o.active_material.name.split(".")[0] != MAT:
        continue
    bm = bmesh.new()
    bm.from_mesh(o.data)
    before = [f.normal.copy() for f in bm.faces]
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    flipped += sum(1 for f, n in zip(bm.faces, before) if f.normal.dot(n) < 0)
    bm.to_mesh(o.data)
    bm.free()
    o.data.update()
if EXPORT:
    for o in bpy.data.objects:
        o.hide_set(False)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB",
                              use_selection=True, export_yup=True, export_skins=True,
                              export_animations=False)
for o in bpy.data.objects:
    if o.name.startswith("Icosphere") or o.type == "ARMATURE":
        o.hide_set(True)
print({"flipped": flipped})
