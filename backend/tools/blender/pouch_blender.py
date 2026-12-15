# Pose Kangaskhan's baby into the pouch, live in Blender (pose mode on the original rip):
# move its root (HipsB, SpineB) by SHIFT (glTF space: x, y up, z forward), fold its legs back
# into the mother by TUCK degrees, lean it back by LEAN, and rest its arms down by ARMS.
# With EXPORT, the pose becomes the rest pose and the model is saved as assets/rigged/115.glb
# (ingestion then uses it in place of the download). Sent by pouch.py.
import math

import bpy
from mathutils import Matrix, Vector

SHIFT, TUCK, LEAN, ARMS, EXPORT = __SHIFT__, __TUCK__, __LEAN__, __ARMS__, __EXPORT__
ROOT, VIEW = r"__ROOT__", "__VIEW__"

for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/115.glb")
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
for o in bpy.data.objects:
    if o.name.startswith("Icosphere"):
        o.hide_set(True)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="POSE")
to_arm = arm.matrix_world.inverted().to_3x3()
BACK = Vector((0, 1, 0))  # Blender world: the model faces -Y, so +Y is behind it
SIDE = to_arm @ Vector((1, 0, 0))
pb = arm.pose.bones


def world_pos(name):
    bpy.context.view_layer.update()
    return arm.matrix_world @ pb[name].head


def turn(name, axis, degrees):
    """Turn a pose bone about an armature-space axis through its own head."""
    bone = pb[name]
    head = bone.matrix.translation.copy()
    rot = Matrix.Rotation(math.radians(degrees), 4, axis.normalized())
    bone.matrix = Matrix.Translation(head) @ rot @ Matrix.Translation(-head) @ bone.matrix
    bpy.context.view_layer.update()


def turn_toward(name, probe, axis, degrees, goal):
    """Turn by +degrees or -degrees, whichever moves `probe` further along world `goal`."""
    start = world_pos(probe)
    turn(name, axis, degrees)
    if (world_pos(probe) - start).dot(goal) < 0:
        turn(name, axis, -2 * degrees)


shift = to_arm @ Vector((SHIFT[0], -SHIFT[2], SHIFT[1]))
for name in ("HipsB", "SpineB"):
    m = pb[name].matrix.copy()
    m.translation += shift
    pb[name].matrix = m
bpy.context.view_layer.update()
for side in "LR":
    turn_toward(f"{side}Thigh2", f"{side}Foot2", SIDE, TUCK, BACK)  # legs fold back, out of view
turn_toward("SpineB", "HeadB", SIDE, LEAN, BACK)  # lean back against the pouch
down = Vector((0, 0, -1))
for side in "LR":
    turn_toward(f"{side}Arm2", f"{side}Hand2", to_arm @ Vector((0, 1, 0)), ARMS, down)  # arms rest down

if EXPORT:
    # Bake the pose into the meshes and make it the rest pose, then save with the skeleton.
    bpy.ops.object.mode_set(mode="OBJECT")
    for o in [o for o in bpy.data.objects if o.type == "MESH" and o.parent == arm]:
        mod = next((m for m in o.modifiers if m.type == "ARMATURE"), None)
        if mod is None:
            continue
        bpy.context.view_layer.objects.active = o
        keep = o.modifiers.new("keep", "ARMATURE")
        keep.object = arm
        bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    for o in bpy.data.objects:
        if o.name.startswith("Icosphere"):
            o.hide_set(False)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=f"{ROOT}/assets/rigged/115.glb", export_format="GLB",
                              use_selection=True, export_yup=True, export_skins=True,
                              export_animations=False)
    for o in bpy.data.objects:
        if o.name.startswith("Icosphere"):
            o.hide_set(True)
else:
    bpy.ops.object.mode_set(mode="OBJECT")

for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces[0].shading.type = "MATERIAL"
        area.spaces[0].overlay.show_overlays = False
        with bpy.context.temp_override(area=area, region=area.regions[-1]):
            bpy.ops.view3d.view_axis(type=VIEW)
            bpy.ops.view3d.view_all()
