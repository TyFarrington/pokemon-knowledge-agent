# Remove a mouth's inner lining from a model whose mouth we close (Farfetch'd): once the beak is
# shut the lining is hidden, except where closing it pushes it out through the cheeks. Deletes
# faces that follow the jaw bones (__BONES__) and whose texture colour is the lining's (dark,
# reddish-purple), then saves the model with its skeleton to assets/rigged/<id>.glb.
import bmesh
import bpy
import numpy as np

ROOT, DEX, BONES = r"__ROOT__", __ID__, __BONES__

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
removed = 0
for o in bpy.data.objects:
    if o.type != "MESH" or o.active_material is None:
        continue
    node = next((n for n in o.active_material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
    if node is None:
        continue
    img = node.image
    w, h = img.size
    px = np.array(img.pixels[:]).reshape(h, w, 4)
    groups = {g.index for g in o.vertex_groups if any(b in g.name for b in BONES)}
    if not groups:
        continue
    uv = o.data.uv_layers.active.data
    jaw_vert = {v.index for v in o.data.vertices if sum(g.weight for g in v.groups if g.group in groups) > 0.3}
    doomed = []
    for poly in o.data.polygons:
        if not any(i in jaw_vert for i in poly.vertices):
            continue
        u = np.mean([uv[l].uv[0] for l in poly.loop_indices]) % 1.0
        v = np.mean([uv[l].uv[1] for l in poly.loop_indices]) % 1.0
        r, g, b, _ = px[int(v * (h - 1)), int(u * (w - 1))]
        if r > g + 0.05 and b > g and max(r, g, b) < 0.8:  # the lining's purple
            doomed.append(poly.index)
    if doomed:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in doomed], context="FACES")
        bm.to_mesh(o.data)
        bm.free()
        removed += len(doomed)
for o in bpy.data.objects:
    o.hide_set(False)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB",
                          use_selection=True, export_yup=True, export_skins=True, export_animations=False)
print({"removed_faces": removed})
