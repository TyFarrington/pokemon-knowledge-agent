# Split a model made of several separate creatures (Exeggcute's eggs) into one object per
# creature, so each can move as a whole piece (rig.bake_node_idle; no skeleton, nothing bends).
# Sent by split.py with __ROOT__, __ID__ and __COUNT__ (how many creatures) filled in.
import bmesh
import bpy
import numpy as np
from mathutils import Vector

ROOT, DEX, COUNT = r"__ROOT__", __ID__, __COUNT__

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
meshes = [o for o in bpy.data.objects if o.type == "MESH"]
bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
if len(meshes) > 1:
    bpy.ops.object.join()
body = bpy.context.view_layer.objects.active

# Loose pieces with their centres and sizes.
bm = bmesh.new()
bm.from_mesh(body.data)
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
    p = np.array([body.data.vertices[i].co for i in idx])
    pieces.append((idx, p.mean(0), float(np.ptp(p, 0).max())))
bm.free()
# Creature centres: the biggest pieces, merging duplicates (rips double some shells).
centres = []
for idx, c, size in sorted(pieces, key=lambda t: -t[2]):
    if all(np.linalg.norm(c - k) > size * 0.3 for k in centres):
        centres.append(c)
    if len(centres) == COUNT:
        break
# Each piece goes to the creature whose centre is nearest; one vertex group per creature.
groups = [body.vertex_groups.new(name=f"part{k + 1}") for k in range(len(centres))]
for idx, c, _ in pieces:
    k = int(np.argmin([np.linalg.norm(c - centre) for centre in centres]))
    groups[k].add(idx, 1.0, "REPLACE")
# Separate by group into objects named Part1..N, each pivoting at its base centre.
parts = []
for k in range(len(centres)):
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    body.vertex_groups.active_index = groups[k].index
    bpy.ops.object.vertex_group_select()
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    new = [o for o in bpy.context.selected_objects if o is not body][0]
    new.name = f"Part{k + 1}"
    pts = np.array([v.co for v in new.data.vertices])
    base = Vector((float(pts[:, 0].mean()), float(pts[:, 1].mean()), float(pts[:, 2].min())))
    bpy.context.scene.cursor.location = base
    bpy.ops.object.select_all(action="DESELECT")
    new.select_set(True)
    bpy.context.view_layer.objects.active = new
    bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
    parts.append(new)
bpy.data.objects.remove(body, do_unlink=True)
bpy.context.scene.cursor.location = (0, 0, 0)
bpy.ops.object.select_all(action="SELECT")
dst = f"{ROOT}/assets/rigged/{DEX}.glb"
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", use_selection=True, export_yup=True,
                          export_skins=False, export_animations=False)
print({"parts": [(p.name, len(p.data.vertices)) for p in parts]})
