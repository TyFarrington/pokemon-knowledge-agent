# Split a model's gas (one material: Koffing's puffs, Weezing's smoke) into one object per puff,
# each pivoting at its own centre, so every puff can swell and drift on its own
# (rig.bake_node_idle; no skeleton, nothing bends). Everything else is left as it is.
# Sent by gas.py with __ROOT__, __ID__ and __MAT__ filled in.
import bmesh
import bpy
import numpy as np

ROOT, DEX, MAT = r"__ROOT__", __ID__, "__MAT__"

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
gas = [o for o in bpy.data.objects if o.type == "MESH" and o.active_material
       and o.active_material.name.split(".")[0] == MAT]
bpy.ops.object.select_all(action="DESELECT")
for o in gas:
    o.select_set(True)
bpy.context.view_layer.objects.active = gas[0]
bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
if len(gas) > 1:
    bpy.ops.object.join()
cloud = bpy.context.view_layer.objects.active
size = max(cloud.dimensions)

# Loose pieces; small bits join the nearest big puff.
bm = bmesh.new()
bm.from_mesh(cloud.data)
bm.verts.ensure_lookup_table()
seen, pieces = set(), []
for v in bm.verts:
    if v.index in seen:
        continue
    stack, idx = [v], []
    seen.add(v.index)
    while stack:
        u = stack.pop()
        idx.append(u.index)
        for e in u.link_edges:
            w = e.other_vert(u)
            if w.index not in seen:
                seen.add(w.index)
                stack.append(w)
    p = np.array([cloud.data.vertices[i].co for i in idx])
    pieces.append((idx, p.mean(0), float(np.ptp(p, 0).max())))
bm.free()
big = [c for _, c, s in pieces if s > 0.15 * size]
centres = []
for c in big:  # rips double some shells: one centre per puff
    if all(np.linalg.norm(c - k) > 0.05 * size for k in centres):
        centres.append(c)
groups = [cloud.vertex_groups.new(name=f"puff{k + 1}") for k in range(len(centres))]
for idx, c, _ in pieces:
    k = int(np.argmin([np.linalg.norm(c - centre) for centre in centres]))
    groups[k].add(idx, 1.0, "REPLACE")
for k in range(len(centres)):
    bpy.ops.object.select_all(action="DESELECT")
    cloud.select_set(True)
    bpy.context.view_layer.objects.active = cloud
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    cloud.vertex_groups.active_index = groups[k].index
    bpy.ops.object.vertex_group_select()
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    new = [o for o in bpy.context.selected_objects if o is not cloud][0]
    new.name = f"Puff{k + 1}"
    bpy.ops.object.select_all(action="DESELECT")
    new.select_set(True)
    bpy.context.view_layer.objects.active = new
    bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
bpy.data.objects.remove(cloud, do_unlink=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB",
                          use_selection=True, export_yup=True, export_skins=False, export_animations=False)
print({"puffs": len(centres)})
