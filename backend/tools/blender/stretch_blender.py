# How much a baked model's edges stretch over its idle, per region (fractions of the bounds):
# a solid part keeps every edge length, so the worst ratio shows any stretching.
import bpy
import numpy as np

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=r"__PATH__")
REGIONS = __REGIONS__
meshes = [o for o in bpy.data.objects if o.type == "MESH" and not o.name.startswith("Icosphere")]
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
idle = next(a for a in bpy.data.actions if a.name.lower().startswith("idle"))
arm.animation_data.action = idle
f0, f1 = (int(x) for x in idle.frame_range)
sc = bpy.context.scene
dg = bpy.context.evaluated_depsgraph_get()


def snapshot():
    out = []
    for o in meshes:
        m = o.evaluated_get(dg).to_mesh()
        out.append(np.array([(o.matrix_world @ v.co)[:] for v in m.vertices]))
        o.evaluated_get(dg).to_mesh_clear()
    return out


sc.frame_set(f0)
dg.update()
rest = snapshot()
allp = np.concatenate(rest)
lo, hi = allp.min(0), allp.max(0)
edges = [np.array([e.vertices[:] for e in o.data.edges]) for o in meshes]
worst = {name: 1.0 for name in REGIONS}
bad = {name: 0 for name in REGIONS}
total = {name: 0 for name in REGIONS}
for f in range(f0, f1 + 1, 3):
    sc.frame_set(f)
    dg.update()
    cur = snapshot()
    for k, o in enumerate(meshes):
        if not len(edges[k]):
            continue
        a, b = edges[k][:, 0], edges[k][:, 1]
        l0 = np.linalg.norm(rest[k][a] - rest[k][b], axis=1)
        l1 = np.linalg.norm(cur[k][a] - cur[k][b], axis=1)
        mid = ((rest[k][a] + rest[k][b]) / 2 - lo) / (hi - lo)
        ok = l0 > 1e-6
        for name, (b0, b1) in REGIONS.items():
            sel = ok & (mid >= b0).all(1) & (mid <= b1).all(1)
            if sel.any():
                r = np.maximum(l1[sel] / l0[sel], l0[sel] / np.maximum(l1[sel], 1e-9))
                worst[name] = max(worst[name], float(r.max()))
                bad[name] = max(bad[name], int((r > 1.25).sum()))
                total[name] = int(sel.sum())
print({k: f"worst {worst[k]:.2f}, {bad[k]}/{total[k]} edges >25%" for k in worst})
