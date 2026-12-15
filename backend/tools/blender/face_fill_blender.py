# Close the hole a game rip leaves in its face for the eyes (Farfetch'd): in the games the eye
# shell sits in the hole and a shader paints the skin around the eyes; elsewhere the shell is
# see-through and the inside of the back of the head shows. A copy of the eye shell, set just
# behind it, becomes part of the body in the head colour, its rim welded to the hole's edge.
# The rig is saved to assets/rigged/<id>.glb (game skeleton, no clips); bake.py <id> then gives
# it the idle. Run in Blender with ROOT, DEX, EYE_MAT, HEAD_AT (a body point in the head colour,
# mesh units) set, e.g. from the MCP: exec(open(path).read(), {"ROOT": ..., ...}).
import re

import bmesh
import bpy
import numpy as np

INSET = 0.3  # mesh units behind the eye shell (the head is ~25 across): eyes draw in front

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
for m in list(bpy.data.materials):  # earlier imports' materials would take the rip's names
    bpy.data.materials.remove(m)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
for o in bpy.data.objects:
    if o.name.startswith("Icosphere"):
        o.hide_set(True)
base = lambda name: re.sub(r"\.\d{3}$", "", name)
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.data.materials]
body = next(o for o in meshes if base(o.data.materials[0].name) == "Body")
eye = next(o for o in meshes if base(o.data.materials[0].name) == EYE_MAT)
for m in bpy.data.materials:
    m.name = base(m.name)  # keep the rip's material names for the pipeline
arm = body.parent

# The head colour: the UV of the body face nearest HEAD_AT.
V = np.array([v.co[:] for v in body.data.vertices])
uvb = body.data.uv_layers.active.data
near = min(body.data.polygons, key=lambda p: np.linalg.norm(V[list(p.vertices)].mean(0) - HEAD_AT))
head_uv = tuple(np.mean([uvb[i].uv[:] for i in near.loop_indices], 0))

fill = eye.copy()
fill.data = eye.data.copy()
bpy.context.scene.collection.objects.link(fill)
fill.data.materials.clear()
fill.data.materials.append(body.data.materials[0])
E = np.array([v.co[:] for v in eye.data.vertices])
lo, hi = E.min(0) - 0.05, E.max(0) + 0.05
inbox = lambda co: all(lo[i] <= co[i] <= hi[i] for i in range(3))
bb = bmesh.new()
bb.from_mesh(body.data)
hole = [v.co.copy() for v in bb.verts if v.is_boundary and inbox(v.co)]
bb.free()
bm = bmesh.new()
bm.from_mesh(fill.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)  # its own UV seams, so only the rim is open
# The hole's edge has points partway along the shell's rim edges: split those edges there, or
# the unshared points leave hairline cracks (the dark inside shows as dashes along the seam).
split = 0
for co in hole:
    rim_now = [v for v in bm.verts if v.is_boundary]
    if min((v.co - co).length for v in rim_now) < 0.02:
        continue
    best = None
    for e in {e for v in rim_now for e in v.link_edges if e.is_boundary}:
        a, b = e.verts[0].co, e.verts[1].co
        t = max(0.0, min(1.0, (co - a).dot(b - a) / (b - a).length_squared))
        d = (a + (b - a) * t - co).length
        if best is None or d < best[0]:
            best = (d, e, t)
    if best and best[0] < 0.1 and 0.0 < best[2] < 1.0:
        _, nv = bmesh.utils.edge_split(best[1], best[1].verts[0], best[2])
        nv.co = co
        split += 1
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
bm.normal_update()
rim = {v for v in bm.verts if v.is_boundary}
ring = {e.other_vert(v) for v in rim for e in v.link_edges} - rim
for v, co in [(v, v.co - v.normal * INSET * (0.5 if v in ring else 1.0)) for v in bm.verts if v not in rim]:
    v.co = co
uvl = bm.loops.layers.uv.active
for f in bm.faces:
    for loop in f.loops:
        loop[uvl].uv = head_uv
bm.to_mesh(fill.data)
bm.free()

# Join and weld only the hole's rim (the rip's panels are unwelded everywhere else: leave them).
n_body = len(body.data.vertices)
bpy.ops.object.select_all(action="DESELECT")
fill.select_set(True)
body.select_set(True)
bpy.context.view_layer.objects.active = body
bpy.ops.object.join()
bm = bmesh.new()
bm.from_mesh(body.data)
bm.verts.ensure_lookup_table()
new_rim = [v for v in bm.verts[n_body:] if v.is_boundary]
old_rim = [v for v in bm.verts[:n_body] if v.is_boundary and inbox(v.co)]
before = len(bm.verts)
bmesh.ops.remove_doubles(bm, verts=new_rim + old_rim, dist=0.02)
welded = before - len(bm.verts)
# Any edge still open in the face is a crack: report it.
w = bm.copy()
bmesh.ops.remove_doubles(w, verts=w.verts, dist=0.01)
open_edges = sum(1 for e in w.edges if e.is_boundary and inbox(e.verts[0].co) and inbox(e.verts[1].co))
w.free()
bm.to_mesh(body.data)
bm.free()

# One texture island for the whole front of the face. The patch and the forehead faces around
# it are spread over several of the rip's islands; anything painted across them (brow.py) shows
# each island edge, as texture filtering pulls in what lies around the island in the atlas
# (light dashes, a curved line). Faces in REGION (glTF metres: x, y up, z forward; facing
# forward) and the patch go to one front projection in a new strip below the rip's art (the art
# keeps the top ART of the texture); their old UVs stay in a second layer, "orig", for brow.py
# to copy their colours from. Every other face only has its v squeezed into the art's part.
ART = 0.5
n_region = 0
if globals().get("REGION"):
    me = body.data
    unit = arm.pose.bones[0].scale[0] if arm.pose.bones else 1.0
    gl = lambda co: np.array([co[0] * unit, co[2] * unit, -co[1] * unit])  # rest units -> glTF metres
    uv = me.uv_layers.active
    orig = me.uv_layers.new(name="orig")
    for i, d in enumerate(uv.data):
        orig.data[i].uv = d.uv
    rlo, rhi = np.array(REGION[0]), np.array(REGION[1])
    picked = []
    for p in me.polygons:
        loops = list(p.loop_indices)
        us = np.array([uv.data[i].uv[:] for i in loops])
        flat = np.ptp(us, 0).max() < 1e-7 and np.allclose(us[0], head_uv)  # the patch
        c = gl(np.mean([me.vertices[v].co[:] for v in p.vertices], 0))
        n = gl(p.normal) / unit
        if flat or (((c >= rlo) & (c <= rhi)).all() and n[2] > 0.2):
            picked.append(p)
    pts = np.array([gl(me.vertices[v].co) for p in picked for v in p.vertices])
    plo, phi = pts.min(0), pts.max(0)
    for d in uv.data:  # the rip's art: top ART of the texture (glTF v down = Blender 1 - v)
        d.uv[1] = 1 - (1 - d.uv[1]) * ART
    m = 0.02  # margin inside the strip
    for p in picked:
        for li in p.loop_indices:
            q = gl(me.vertices[me.loops[li].vertex_index].co)
            u = m + (1 - 2 * m) * (q[0] - plo[0]) / (phi[0] - plo[0])
            v = ART + (1 - ART) * (m + (1 - 2 * m) * (phi[1] - q[1]) / (phi[1] - plo[1]))
            uv.data[li].uv = (u, 1 - v)
    n_region = len(picked)

# The rip's 1/39.37 scale lives on its root joint, which Blender keeps only in the pose: put it
# on the armature so the export keeps the model's size.
scale = arm.pose.bones[0].scale[0] if arm.pose.bones else 1.0
arm.scale = (scale, scale, scale)
bpy.ops.object.select_all(action="DESELECT")
arm.select_set(True)
for o in arm.children:
    o.select_set(True)
bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB", use_selection=True,
                          export_yup=True, export_skins=True, export_animations=False)
print({"rim_points_split": split, "rim_welded": welded, "open_face_edges": open_edges, "scale": scale,
       "face_island_faces": n_region})
