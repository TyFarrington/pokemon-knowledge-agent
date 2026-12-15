# Fix a generated model's bad eye by geometry, not texture painting (Perrserker): copy the good
# side of the face (eye and the fur around it, with its own texture) across the head's centre
# line, snap it onto the bad side's surface and lift it a hair, so it covers the bad eye with a
# matching one. Positions are fractions of the model's bounds. Overwrites assets/models/<id>.glb.
import json

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT, DEX = r"__ROOT__", int("__ID__")
CFG = json.loads("""__CFG__""")
path = f"{ROOT}/assets/models/{DEX}.glb"
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=path)
body = next(x for x in bpy.data.objects if x.type == "MESH")
mw = body.matrix_world
P = np.array([mw @ v.co for v in body.data.vertices])
lo, hi = P.min(0), P.max(0)
S = hi - lo
size = float(S.max())
good = lo + np.array(CFG["good_eye"]) * S
# The head's centre line: the middle of the head's width at eye height.
if "mid_x" in CFG:  # measured (midpoint of the two eyes): arms or props at eye height skew it
    mid_x = float(lo[0] + CFG["mid_x"] * S[0])
else:
    band = P[np.abs(P[:, 2] - good[2]) < 0.04 * S[2]]
    mid_x = float((np.percentile(band[:, 0], 2) + np.percentile(band[:, 0], 98)) / 2)

bm = bmesh.new()
bm.from_mesh(body.data)
bvh = BVHTree.FromBMesh(bm)  # the body's surface, in its local space
keep = [f for f in bm.faces if np.linalg.norm((np.array(mw @ f.calc_center_median()) - good) / size) < CFG["patch_r"]]
bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in set(keep)], context="FACES")
me = bpy.data.meshes.new("FaceMirror")
bm.to_mesh(me)
bm.free()
patch = bpy.data.objects.new("FaceMirror", me)
patch.matrix_world = mw.copy()
bpy.context.scene.collection.objects.link(patch)
for m in body.data.materials:
    patch.data.materials.append(m)
inv = mw.inverted()
lift = size * CFG.get("lift", 0.0015)
for v in me.vertices:
    w = mw @ v.co
    w.x = 2 * mid_x - w.x
    local = inv @ w
    hit, normal, _, _ = bvh.find_nearest(local)
    v.co = (hit + normal * (lift / max(mw.to_scale()))) if hit is not None else local
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.reverse_faces(bm, faces=bm.faces)  # mirroring turns faces inside out
bm.to_mesh(me)
bm.free()
me.update()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=True)
print({"patch_faces": len(keep), "mid_x_frac": round((mid_x - lo[0]) / S[0], 3)})
