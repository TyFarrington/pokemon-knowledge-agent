# Delete stray loose pieces from a generated model (TRELLIS sometimes doubles a prop: Mr. Rime's
# cane). Welds the fragments first, then removes every loose piece whose bounds lie inside
# BOX (fractions of the model's bounds: [[x0, y0, z0], [x1, y1, z1]]) and that are mostly the
# colour range MATCH ({"r": [lo, hi], "g": [lo, hi], "b": [lo, hi]}, 0..1; data, never code).
# Overwrites assets/models/<id>.glb.
import json

import bmesh
import bpy
import numpy as np

ROOT, DEX = r"__ROOT__", int("__ID__")
BOX = [[float(x) for x in row] for row in json.loads("__BOX__")]
MATCH = json.loads("__MATCH__")
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
path = f"{ROOT}/assets/models/{DEX}.glb"
bpy.ops.import_scene.gltf(filepath=path)
o = next(x for x in bpy.data.objects if x.type == "MESH")
bm = bmesh.new()
bm.from_mesh(o.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 * max(o.dimensions))
bm.to_mesh(o.data)
bm.free()
img = next(n.image for n in o.active_material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image)
w, h = img.size
px = np.array(img.pixels[:]).reshape(h, w, 4)
uv = o.data.uv_layers.active.data
col = np.zeros((len(o.data.vertices), 3))
for poly in o.data.polygons:
    for li in poly.loop_indices:
        u, v = uv[li].uv
        col[o.data.loops[li].vertex_index] = px[int((v % 1) * (h - 1)), int((u % 1) * (w - 1)), :3]
match = np.ones(len(col), bool)
for i, ch in enumerate("rgb"):
    lo_, hi_ = (float(x) for x in MATCH.get(ch, [0.0, 1.0]))
    match &= (col[:, i] >= lo_) & (col[:, i] <= hi_)
P = np.array([o.matrix_world @ v.co for v in o.data.vertices])
lo, hi = P.min(0), P.max(0)
span = hi - lo
box_lo, box_hi = lo + np.array(BOX[0]) * span, lo + np.array(BOX[1]) * span
bm = bmesh.new()
bm.from_mesh(o.data)
bm.verts.ensure_lookup_table()
seen, doomed = set(), []
for v in bm.verts:
    if v.index in seen:
        continue
    stack, idx = [v], []
    seen.add(v.index)
    while stack:
        u = stack.pop()
        idx.append(u.index)
        for e in u.link_edges:
            x = e.other_vert(u)
            if x.index not in seen:
                seen.add(x.index)
                stack.append(x)
    p = P[idx]
    if (p.min(0) >= box_lo).all() and (p.max(0) <= box_hi).all() and match[idx].mean() > 0.5:
        doomed.extend(idx)
bmesh.ops.delete(bm, geom=[bm.verts[i] for i in doomed], context="VERTS")
bm.to_mesh(o.data)
bm.free()
o.data.update()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=True)
print({"removed_verts": len(doomed)})
