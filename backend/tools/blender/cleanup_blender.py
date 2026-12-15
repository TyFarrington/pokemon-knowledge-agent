# Standard cleanup for a game rip whose surfaces look see-through or caved in (Farfetch'd):
# merge duplicate seam vertices, recalculate every face to point outward, and make the solid
# body single-sided (inside faces aren't drawn, so interior pieces can't show through gaps).
# Overlay materials (__OVERLAYS__: eyes, decals) are left as they are. Saves the model with its
# skeleton to assets/rigged/<id>.glb. Sent by cleanup.py.
import bmesh
import bpy

ROOT, DEX, OVERLAYS = r"__ROOT__", __ID__, __OVERLAYS__
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
report = {}
for o in bpy.data.objects:
    if o.type != "MESH" or o.active_material is None:
        continue
    base = o.active_material.name.split(".")[0]
    if base in OVERLAYS:
        continue
    bm = bmesh.new()
    bm.from_mesh(o.data)
    n0 = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 * max(o.dimensions))
    before = {f.index: f.normal.copy() for f in bm.faces}
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    flipped = sum(1 for f in bm.faces if f.normal.dot(before[f.index]) < 0)
    # Open pieces (a face mask set into the head) can be wound inward as a whole, which
    # recalculation can't fix: flip each loose piece whose faces mostly point toward the
    # model's centre line (inward) rather than away from it.
    import numpy as np
    pts = np.array([v.co for v in bm.verts])
    axis_lo, axis_hi = pts.min(0), pts.max(0)
    centre_xy = (axis_lo[:2] + axis_hi[:2]) / 2
    seen, pieces_flipped = set(), 0
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, island = [f], []
        seen.add(f.index)
        while stack:
            g = stack.pop()
            island.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        stack.append(h)
        score = 0.0
        for g in island:
            c = g.calc_center_median()
            out = np.array([c.x - centre_xy[0], c.y - centre_xy[1], 0.0])
            if np.linalg.norm(out) > 1e-9:
                score += float(np.dot(np.array(g.normal), out / np.linalg.norm(out))) * g.calc_area()
        if score < 0:
            bmesh.ops.reverse_faces(bm, faces=island)
            pieces_flipped += 1
    bm.to_mesh(o.data)
    bm.free()
    o.data.update()
    report.setdefault("pieces_flipped", 0)
    report["pieces_flipped"] += pieces_flipped
    try:
        bpy.context.view_layer.objects.active = o
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    except RuntimeError:
        pass
    o.data.shade_smooth()
    o.data.set_sharp_from_angle(angle=1.05)
    for m in o.data.materials:
        m.use_backface_culling = True
    report[base] = {"merged": n0 - len(o.data.vertices), "flipped": flipped}
for o in bpy.data.objects:
    o.hide_set(False)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB",
                          use_selection=True, export_yup=True, export_skins=True, export_animations=False)
print(report)
