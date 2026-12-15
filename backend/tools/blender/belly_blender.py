# Smooth out dents a generated model has on its surface (Perrserker's belly circles) and repaint
# them: around each spot (fractions of the bounds) the points sunk inward compared with the
# surface around them are relaxed level with it, and the faces there that are body-coloured
# (not white fur, not black) take a clean body colour from elsewhere in the same texture.
# Overwrites assets/models/<id>.glb. Sent by belly.py with __ROOT__, __ID__, __CFG__.
import json

import bmesh
import bpy
import numpy as np

ROOT, DEX = r"__ROOT__", int("__ID__")
CFG = json.loads("""__CFG__""")
path = f"{ROOT}/assets/models/{DEX}.glb"
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=path)
o = max((x for x in bpy.data.objects if x.type == "MESH"), key=lambda x: len(x.data.vertices))
img = next(n.image for n in o.active_material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image)
w, h = img.size
px = np.array(img.pixels[:]).reshape(h, w, 4)[..., :3]
bm = bmesh.new()
bm.from_mesh(o.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 * max(o.dimensions))
bm.verts.ensure_lookup_table()
bm.normal_update()
uvl = bm.loops.layers.uv.active
P = np.array([v.co[:] for v in bm.verts])
N = np.array([v.normal[:] for v in bm.verts])
size = float(np.ptp(P, 0).max())
W = np.array([(o.matrix_world @ v.co)[:] for v in bm.verts])
lo, hi = W.min(0), W.max(0)
F = (W - lo) / (hi - lo)
nb = [[e.other_vert(bm.verts[i]).index for e in bm.verts[i].link_edges] for i in range(len(bm.verts))]
spots = [np.array(s) for s in CFG["spots"]]
near = np.min([np.linalg.norm(F - s, axis=1) for s in spots], axis=0)
reg = np.nonzero(near < CFG["radius"])[0]
# 1. Dents: points that smoothing pushes outward (they sit below the surface around them).
sm = P.copy()
for _ in range(30):
    new = sm.copy()
    for i in reg:
        if nb[i]:
            new[i] = sm[nb[i]].mean(0)
    sm = new
out = ((sm - P) * N).sum(1)
dent = set(reg[out[reg] > CFG["depth"] * size].tolist())
area = set(dent)
for _ in range(3):
    area |= {x for u in list(area) for x in nb[u]}
area = np.array(sorted(area), dtype=int)
fix = P.copy()
for _ in range(120):  # relax the dents with their rim held: level with the surface around
    new = fix.copy()
    for i in area:
        if nb[i]:
            new[i] = fix[nb[i]].mean(0)
    fix = new
for i in area:
    bm.verts[i].co = fix[i].tolist()


# 2. Colour: body-coloured faces near the spots take one clean body texel.
def face_rgb(f):
    u = np.mean([lp[uvl].uv[0] for lp in f.loops]) % 1
    v = np.mean([lp[uvl].uv[1] for lp in f.loops]) % 1
    return px[int(v * (h - 1)), int(u * (w - 1))]


body = np.array(CFG["body_rgb"])
targets, best, best_d = [], None, 9.0
for f in bm.faces:
    c = (np.array((o.matrix_world @ f.calc_center_median())[:]) - lo) / (hi - lo)
    rgb = face_rgb(f)
    lum = float(rgb.mean())
    d_spot = min(np.linalg.norm(c - s) for s in spots)
    if d_spot < CFG["paint_radius"] and 0.25 < lum < 0.82:
        targets.append(f)
    d = float(np.linalg.norm(rgb - body))
    if d < best_d and d_spot > CFG["paint_radius"] + 0.05 and CFG["clean_z"][0] < c[2] < CFG["clean_z"][1]:
        best_d = d
        best = (float(np.mean([lp[uvl].uv[0] for lp in f.loops])), float(np.mean([lp[uvl].uv[1] for lp in f.loops])))
for f in targets:
    for lp in f.loops:
        lp[uvl].uv = best
bm.to_mesh(o.data)
bm.free()
o.data.update()
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_yup=True)
print({"dent_points": len(dent), "smoothed": len(area), "repainted_faces": len(targets)})
