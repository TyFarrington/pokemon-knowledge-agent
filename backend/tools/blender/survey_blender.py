# Loose-part survey of skeleton-less models: per model, how many separate pieces and how big.
import bpy, bmesh, json
import numpy as np
out = {}
for dex in __IDS__:
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.import_scene.gltf(filepath=fr"__ROOT__/.cache/pokemon3d/originals/{dex}.glb")
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    allp = np.concatenate([np.array([o.matrix_world @ v.co for v in o.data.vertices]) for o in meshes])
    size = float(np.ptp(allp, 0).max())
    parts = []
    for o in meshes:
        bm = bmesh.new(); bm.from_mesh(o.data); bm.verts.ensure_lookup_table()
        seen = set()
        for v in bm.verts:
            if v.index in seen: continue
            stack, n, idx = [v], 0, []
            seen.add(v.index)
            while stack:
                u = stack.pop(); n += 1; idx.append(u.index)
                for e in u.link_edges:
                    w = e.other_vert(u)
                    if w.index not in seen: seen.add(w.index); stack.append(w)
            p = np.array([o.matrix_world @ o.data.vertices[i].co for i in idx])
            parts.append((round(float(np.ptp(p, 0).max()) / size, 2), n, o.active_material.name if o.active_material else ""))
        bm.free()
    parts.sort(reverse=True)
    big = [p for p in parts if p[0] > 0.15]
    out[dex] = {"meshes": len(meshes), "parts": len(parts), "big": big[:8]}
print(json.dumps(out))
