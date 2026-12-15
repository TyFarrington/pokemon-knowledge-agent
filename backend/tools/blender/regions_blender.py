# Cut a one-mesh model into solid parts by where its loose pieces sit (Sirfetch'd: sword arm,
# shield arm, feet, body), each part pivoting at its own joint, so each can move whole
# (rig.bake_node_idle; no skeleton, nothing bends). Sent by regions.py with __ROOT__, __ID__,
# __REGIONS__ filled in: a list of {name, x:[lo,hi], z:[lo,hi], pivot:[x,z]} in fractions of the
# model's width (x, Blender X) and height (z); a piece goes to the first region holding its
# centre, and anything left is "Body" (pivot at its base centre).
import json

import bmesh
import bpy
import numpy as np
from mathutils import Vector

ROOT, DEX = r"__ROOT__", __ID__
REGIONS = json.loads(r"""__REGIONS__""")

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
whole = bpy.context.view_layer.objects.active
P = np.array([v.co for v in whole.data.vertices])
lo, hi = P.min(0), P.max(0)
span = hi - lo

bm = bmesh.new()
bm.from_mesh(whole.data)
bm.verts.ensure_lookup_table()
seen, assign = set(), {}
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
    c = (P[idx].mean(0) - lo) / span
    name = next((r["name"] for r in REGIONS if r["x"][0] <= c[0] <= r["x"][1] and r["z"][0] <= c[2] <= r["z"][1]), "Body")
    assign.setdefault(name, []).extend(idx)
bm.free()

counts = {}
groups = {}
for name, idx in assign.items():  # all groups first: separating renumbers what's left
    if name != "Body":
        groups[name] = whole.vertex_groups.new(name=name)
        groups[name].add(idx, 1.0, "REPLACE")
for name, g in groups.items():
    bpy.ops.object.select_all(action="DESELECT")
    whole.select_set(True)
    bpy.context.view_layer.objects.active = whole
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    whole.vertex_groups.active_index = g.index
    bpy.ops.object.vertex_group_select()
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    part = [o for o in bpy.context.selected_objects if o is not whole][0]
    part.name = name
    region = next(r for r in REGIONS if r["name"] == name)
    pts = np.array([v.co for v in part.data.vertices])
    pivot = Vector((lo[0] + region["pivot"][0] * span[0], float(pts[:, 1].mean()), lo[2] + region["pivot"][1] * span[2]))
    bpy.context.scene.cursor.location = pivot
    bpy.ops.object.select_all(action="DESELECT")
    part.select_set(True)
    bpy.context.view_layer.objects.active = part
    bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
    counts[name] = len(part.data.vertices)
whole.name = "Body"
pts = np.array([v.co for v in whole.data.vertices])
bpy.context.scene.cursor.location = Vector((float(pts[:, 0].mean()), float(pts[:, 1].mean()), float(pts[:, 2].min())))
bpy.ops.object.select_all(action="DESELECT")
whole.select_set(True)
bpy.context.view_layer.objects.active = whole
bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
counts["Body"] = len(whole.data.vertices)
bpy.context.scene.cursor.location = (0, 0, 0)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB",
                          use_selection=True, export_yup=True, export_skins=False, export_animations=False)
print(counts)
