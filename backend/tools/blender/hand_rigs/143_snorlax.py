# Snorlax (143), the rig the user approved: hand-placed bones (fractions of its bounds), bone
# heat weights, then the seam weld. Run the three parts in a clean Blender scene, in order.
# ---- 1. import ----
# Clear the scene, import one cached model, frame it, and report its shape by height slices.
import bpy
import numpy as np

SRC = r"__ROOT__/.cache/pokemon3d/originals/143.glb"

bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
for block in (bpy.data.meshes, bpy.data.armatures, bpy.data.materials, bpy.data.images):
    for item in list(block):
        if item.users == 0:
            block.remove(item)
bpy.ops.import_scene.gltf(filepath=SRC)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
pts = np.concatenate(
    [np.array([o.matrix_world @ v.co for v in o.data.vertices]) for o in meshes]
)
lo, hi = pts.min(0), pts.max(0)
print("objects", [(o.name, o.type) for o in bpy.context.scene.objects])
print("bounds lo", lo.round(3), "hi", hi.round(3))
# Width (X) and depth (Y; front is -Y) of the body at each tenth of its height.
for i in range(10):
    z0 = lo[2] + (hi[2] - lo[2]) * i / 10
    z1 = lo[2] + (hi[2] - lo[2]) * (i + 1) / 10
    s = pts[(pts[:, 2] >= z0) & (pts[:, 2] < z1)]
    if len(s):
        print(f"z {z0:.2f}-{z1:.2f}: x {s[:,0].min():.2f}..{s[:,0].max():.2f}  y {s[:,1].min():.2f}..{s[:,1].max():.2f}  n={len(s)}")
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_all()
        area.spaces[0].shading.type = "MATERIAL"

# ---- 2. skeleton + bone heat ----
# Build a skeleton for the imported mesh from a spec, bind it with automatic weights, and show
# it in the viewport. Bone names follow rig.py's roles (Waist, Spine1, Neck, Head, LArm...).
# Spec positions are fractions of the model's bounds: x of the half-width (+ is the model's
# left), y of the half-depth (- is the front), z of the height (0 = feet).
import bpy
import numpy as np
from mathutils import Vector

SPEC = {  # name: (parent, head, tail)
    "Waist": (None, (0, 0.05, 0.18), (0, 0.05, 0.42)),
    "Spine1": ("Waist", (0, 0.05, 0.42), (0, 0.05, 0.66)),
    "Neck": ("Spine1", (0, 0.05, 0.66), (0, 0.05, 0.74)),
    "Head": ("Neck", (0, 0.05, 0.74), (0, 0.05, 1.0)),
    "LArm": ("Spine1", (0.55, 0.0, 0.62), (0.78, 0.0, 0.62)),
    "LForearm": ("LArm", (0.78, 0.0, 0.62), (0.92, 0.0, 0.62)),
    "LHand": ("LForearm", (0.92, 0.0, 0.62), (1.0, 0.0, 0.62)),
    "LThigh": ("Waist", (0.32, 0.0, 0.3), (0.36, -0.1, 0.12)),
    "LLeg": ("LThigh", (0.36, -0.1, 0.12), (0.38, -0.2, 0.04)),
    "LFoot": ("LLeg", (0.38, -0.2, 0.04), (0.38, -0.55, 0.02)),
}

meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
for o in bpy.context.scene.objects:
    if o.type == "ARMATURE":
        bpy.data.objects.remove(o)
pts = np.concatenate([np.array([o.matrix_world @ v.co for v in o.data.vertices]) for o in meshes])
lo, hi = pts.min(0), pts.max(0)
half = (hi - lo) / 2
mid = (hi + lo) / 2


def place(f):
    return Vector((mid[0] + f[0] * half[0], mid[1] + f[1] * half[1], lo[2] + f[2] * (hi[2] - lo[2])))


def mirrored(spec):
    out = dict(spec)
    for name, (parent, head, tail) in spec.items():
        if name[0] == "L" and name[1].isupper():
            flip = lambda p: (-p[0], p[1], p[2])
            rparent = "R" + parent[1:] if parent and parent[0] == "L" and parent[1].isupper() else parent
            out["R" + name[1:]] = (rparent, flip(head), flip(tail))
    return out


bpy.ops.object.select_all(action="DESELECT")
arm_data = bpy.data.armatures.new("Armature")
rig = bpy.data.objects.new("Armature", arm_data)
bpy.context.scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")
spec = mirrored(SPEC)
for name, (parent, head, tail) in spec.items():
    bone = arm_data.edit_bones.new(name)
    bone.head, bone.tail = place(head), place(tail)
for name, (parent, _, _) in spec.items():
    if parent:
        arm_data.edit_bones[name].parent = arm_data.edit_bones[parent]
bpy.ops.object.mode_set(mode="OBJECT")

# Automatic (bone heat) weights; report any vertex no bone reached.
for o in meshes:
    o.select_set(True)
rig.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.parent_set(type="ARMATURE_AUTO")
for o in meshes:
    unweighted = sum(1 for v in o.data.vertices if not v.groups)
    print(o.name, "verts", len(o.data.vertices), "unweighted", unweighted)
rig.show_in_front = True
arm_data.display_type = "STICK"
print("bones", list(spec))

# ---- 3. seam weld ----
# Seam vertices are duplicated (one copy per UV island). Give every copy at the same position the
# averaged weights so seams can't open when bones move, after one light smoothing pass.
import bpy
from collections import defaultdict

for o in [o for o in bpy.context.scene.objects if o.type == "MESH"]:
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
    bpy.ops.object.vertex_group_smooth(group_select_mode="ALL", factor=0.5, repeat=2)
    bpy.ops.object.mode_set(mode="OBJECT")
    spots = defaultdict(list)
    for v in o.data.vertices:
        spots[tuple(round(c, 4) for c in v.co)].append(v)
    welded = 0
    for verts in spots.values():
        if len(verts) < 2:
            continue
        total = defaultdict(float)
        for v in verts:
            for g in v.groups:
                total[g.group] += g.weight / len(verts)
        for v in verts:
            for gi, w in total.items():
                o.vertex_groups[gi].add([v.index], w, "REPLACE")
        welded += len(verts)
    print(o.name, "seam vertices welded:", welded)

# ---- 4. export ----
# Export the rigged model (mesh + skeleton, no animation; rig.py bakes the idle).
import bpy

DST = r"__ROOT__/assets/rigged/143.glb"
import os

os.makedirs(os.path.dirname(DST), exist_ok=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(
    filepath=DST,
    export_format="GLB",
    use_selection=True,
    export_yup=True,
    export_skins=True,
    export_animations=False,
    export_apply=False,
    export_image_format="AUTO",
)
print("wrote", DST, os.path.getsize(DST))
