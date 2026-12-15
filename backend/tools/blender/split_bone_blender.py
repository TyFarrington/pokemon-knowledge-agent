# Split one bone of a game rig into a chain, live in Blender (sent by split_bone.py): a tail
# skinned to a single bone can only swing as a rigid stick (Moltres). The chain follows the
# vertices that bone drives, root to farthest point, through the middle of each band along the
# way (so a curved tail gets a curved chain). Each of those vertices then shares the bone's
# weight between the two nearest chain bones by where it sits along the chain, so the tail bends
# smoothly. Every other bone, weight and clip is kept. With EXPORT the model is saved as
# assets/rigged/<id>.glb (ingestion uses it in place of the download).
import bpy
import numpy as np
from mathutils import Vector

ROOT, DEX, BONE, COUNT, EXPORT, VIEW = r"__ROOT__", __DEX__, "__BONE__", __COUNT__, __EXPORT__, "__VIEW__"

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
for a in list(bpy.data.actions):
    bpy.data.actions.remove(a)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{DEX}.glb")
for o in [o for o in bpy.data.objects if o.name.startswith("Icosphere")]:
    bpy.data.objects.remove(o, do_unlink=True)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.vertex_groups.get(BONE)]

# The vertices the bone drives (world space) and how much.
pts, refs = [], []
for o in meshes:
    g = o.vertex_groups[BONE].index
    for v in o.data.vertices:
        w = next((x.weight for x in v.groups if x.group == g), 0.0)
        if w > 0:
            pts.append(tuple(o.matrix_world @ v.co))
            refs.append((o, v.index, w))
pts = np.array(pts)
bone = arm.data.bones[BONE]
root = np.array(arm.matrix_world @ bone.head_local)
strong = pts[np.array([w for _, _, w in refs]) > 0.5]
d = np.linalg.norm(strong - root, axis=1)
tip = strong[np.argmax(d)]
# Joints: the root, the middle of each band of distance from it, the farthest point.
joints = [root]
for f in np.linspace(0, 1, COUNT + 1)[1:-1]:
    band = np.abs(d / d.max() - f) < 0.5 / COUNT
    joints.append(strong[band].mean(0) if band.any() else root + f * (tip - root))
joints.append(tip)

# Bones: the original becomes <BONE>1 (its clips keep driving the root), then <BONE>2..N.
to_arm = arm.matrix_world.inverted()
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
eb = arm.data.edit_bones
first = eb[BONE]
first.name = f"{BONE}1"
names = [first.name]
first.head, first.tail = to_arm @ Vector(joints[0]), to_arm @ Vector(joints[1])
parent = first
for i in range(1, COUNT):
    b = eb.new(f"{BONE}{i + 1}")
    b.head, b.tail = to_arm @ Vector(joints[i]), to_arm @ Vector(joints[i + 1])
    b.roll = first.roll
    b.parent, b.use_connect = parent, True
    names.append(b.name)
    parent = b
bpy.ops.object.mode_set(mode="OBJECT")
for o in meshes:  # renaming the bone renamed its vertex group too
    for n in names[1:]:
        o.vertex_groups.new(name=n)

# Weights: position along the chain (0 = root, COUNT = tip), shared by the two nearest bones
# (bone k spans k..k+1; its weight peaks at its middle).
segs = [(np.array(joints[i]), np.array(joints[i + 1])) for i in range(COUNT)]


def along(p):
    best, at = 1e18, 0.0
    for i, (a, b) in enumerate(segs):
        ab = b - a
        t = float(np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0, 1))
        dist = np.linalg.norm(a + t * ab - p)
        if dist < best:
            best, at = dist, i + t
    return at


for (o, vi, w), p in zip(refs, pts):
    x = along(p) - 0.5  # bone centres sit at k + 0.5
    k = int(np.clip(np.floor(x), 0, COUNT - 1))
    f = float(np.clip(x - k, 0, 1)) if 0 <= x <= COUNT - 1 else (0.0 if x < 0 else 1.0)
    if x >= COUNT - 1:
        k, f = COUNT - 1, 0.0
    shares = {names[k]: w * (1 - f)}
    if f > 0 and k + 1 < COUNT:
        shares[names[k + 1]] = w * f
    for n in names:
        o.vertex_groups[n].remove([vi])
    for n, s in shares.items():
        if s > 1e-4:
            o.vertex_groups[n].add([vi], s, "REPLACE")

report = {"vertices": len(refs), "joints": [[round(c, 3) for c in j] for j in joints]}
if EXPORT:
    for o in bpy.data.objects:
        o.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=f"{ROOT}/assets/rigged/{DEX}.glb", export_format="GLB", use_selection=True,
        export_yup=True, export_skins=True, export_animations=True, export_animation_mode="ACTIONS",
        export_apply=False,
    )
    report["exported"] = f"assets/rigged/{DEX}.glb"

for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = True
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type=VIEW)
            bpy.ops.view3d.view_all()
print(report)
