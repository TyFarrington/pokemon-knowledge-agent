# Re-rig skeleton-less models inside a running Blender (see the 3d-model-rigging skill).
# Sent over the BlenderMCP socket by rerig.py, which fills __CFG__ and __ROOT__. Per model:
# import the cached rip, build a skeleton for its body plan from mesh landmarks (bones named for
# app/ingest/rig.py roles), weight a cleaned proxy and copy the weights back, confine arm
# weights to the arms, weld seam duplicates, export to assets/rigged/<id>.glb.
import json
import os
from collections import defaultdict

import bmesh
import bpy
import numpy as np
from mathutils import Vector

ROOT = r"__ROOT__"
CFG = json.loads(r"""__CFG__""")  # tools/blender/traits.py: for_blender(ids)
IDS = CFG["ids"]


def has(dex, feature):
    return feature in CFG["features"][str(dex)]




def clear():
    for o in list(bpy.data.objects):  # hidden ones too (glTF bone-shape spheres)
        bpy.data.objects.remove(o, do_unlink=True)
    for block in (bpy.data.meshes, bpy.data.armatures, bpy.data.materials, bpy.data.images, bpy.data.actions):
        for item in list(block):
            if item.users == 0:
                block.remove(item)


def landmarks(pts, wants_tail=False, big_head=False):
    """Biped bones from the mesh. Shoulders sit where the thick torso narrows into a thin arm
    (the armpit), and the arm bones follow the arm's own centre line, so drooping arms get a
    real elbow. A tail is any part reaching well behind the body."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (hi[0] + lo[0]) / 2
    z = (pts[:, 2] - lo[2]) / h
    x = np.abs(pts[:, 0] - cx)
    slices = np.linspace(0, 1, 21)
    mid = (slices[:-1] + slices[1:]) / 2
    width = np.array([x[(z >= a) & (z < b)].max(initial=0) for a, b in zip(slices[:-1], slices[1:])])
    band = (mid > (0.15 if big_head else 0.3)) & (mid < 0.85)  # big heads: arms sit low, under it
    tip_i = np.flatnonzero(band)[np.argmax(width[band])]
    tip_z, tip = mid[tip_i], width[tip_i]
    above = (mid > tip_z) & (mid < (0.65 if big_head else 0.92))  # big heads: neck just above the arms
    neck_z = float(mid[above][np.argmin(width[above])]) if above.any() else 0.75
    neck_z = float(np.clip(neck_z, tip_z + 0.04, 0.85))
    yc = float(np.median(pts[:, 1]))
    # Armpit: scan outward in x across the upper body; the torso is tall, an arm is thin.
    upper = (z > max(0.2, tip_z - 0.25)) & (z < neck_z + 0.02)
    bins = np.linspace(0, tip, 25)
    thick = []
    for a, b in zip(bins[:-1], bins[1:]):
        sel = upper & (x >= a) & (x < b)
        thick.append(float(np.ptp(z[sel])) if sel.sum() > 2 else 0.0)
    thick = np.array(thick)
    core = thick[:3].max() if thick[:3].max() > 0 else 1.0
    thin = np.flatnonzero((thick < 0.55 * core) & (np.arange(len(thick)) >= 2))
    arm_r = float(np.median(thick[thin][thick[thin] > 0])) * h / 2 if len(thin) and (thick[thin] > 0).any() else 0.06 * h
    shoulder_x = float(bins[thin[0]]) if len(thin) else 0.4 * tip
    shoulder_x = float(np.clip(shoulder_x, 0.2 * tip, 0.75 * tip))
    # Arm centre line: mean (y, z) of the arm's vertices across x, from armpit to tip.
    side = upper & (pts[:, 0] - cx > 0)

    def centre(xa, near_z=None):
        for reach in (0.06, 0.15):
            sel = side & (np.abs(x - xa) < reach * tip)
            if near_z is not None:
                sel &= np.abs(z - near_z) < 0.08  # stay on the arm, off the body beside it
            if sel.sum() >= 2:
                return float(np.mean(pts[sel, 1])), float(np.mean(z[sel]))
        return None

    # Trace from the fingertip inward: each sample keeps to the height of the one before, so a
    # wide belly or chest beside the arm (Snorlax) never pulls the line down.
    span = tip - shoulder_x
    fracs = (1.0, 0.85, 0.5, 0.0)
    traced, prev = {}, None
    for f in fracs:
        c = centre(shoulder_x + f * span, prev) or centre(shoulder_x + f * span) or (yc, prev or tip_z)
        traced[f] = c
        prev = c[1]
    arm_line = [(shoulder_x + f * span, *traced[f]) for f in (0.0, 0.5, 0.85, 1.0)]
    # A real arm runs fairly straight; a zig-zag means the samples caught other parts (Blissey's
    # curls against its body). Then use a straight line from the armpit to the fingertip.
    pts_line = np.array([[xa, ya, za * h] for xa, ya, za in arm_line])
    segs = np.diff(pts_line, axis=0)
    segs /= np.maximum(np.linalg.norm(segs, axis=1, keepdims=True), 1e-12)
    if (np.sum(segs[:-1] * segs[1:], axis=1) < 0.35).any():
        (x0, y0, z0), (x3, y3, z3) = arm_line[0][:3], arm_line[-1][:3]
        arm_line = [(x0 + f * (x3 - x0), y0 + f * (y3 - y0), z0 + f * (z3 - z0)) for f in (0.0, 0.5, 0.85, 1.0)]
        straightened = True
    else:
        straightened = False
    # The shoulder joint sits a little inside the torso, on the line the arm itself runs along
    # (samples at the armpit catch body vertices and sit too low, making the arm look raised).
    (_, ye, ze), (xw, yw, zw) = arm_line[1][:3], arm_line[2][:3]
    f = (arm_line[1][0] - shoulder_x * 0.85) / max(xw - arm_line[1][0], 1e-9)
    # Short arms (Snorlax's stubs end in claws that tilt the line) can't move it far: at most
    # 5% of the height from the elbow.
    arm_line[0] = (shoulder_x * 0.85, ye + (ye - yw) * f, ze + float(np.clip((ze - zw) * f, -0.05, 0.05)))
    feet = pts[z < 0.08]
    foot_x = float(np.median(np.abs(feet[:, 0] - cx))) if len(feet) else 0.25 * tip
    foot_front = float(feet[:, 1].min()) if len(feet) else lo[1]
    arm_z = arm_line[0][2]
    hip_z = min(0.3, arm_z * 0.6)
    leg_x = max(foot_x, 0.08 * tip)

    def P(fx, y, fz):
        return Vector((cx + fx, y, lo[2] + fz * h))

    def A(j):
        return P(arm_line[j][0], arm_line[j][1], arm_line[j][2])

    spec = {
        "Waist": (None, P(0, yc, hip_z * 0.6), P(0, yc, (hip_z + arm_z) / 2)),
        "Spine1": ("Waist", P(0, yc, (hip_z + arm_z) / 2), P(0, yc, neck_z - 0.02)),
        "Neck": ("Spine1", P(0, yc, neck_z - 0.02), P(0, yc, neck_z + 0.04)),
        "Head": ("Neck", P(0, yc, neck_z + 0.04), P(0, yc, 1.0)),
        "LArm": ("Spine1", A(0), A(1)),
        "LForearm": ("LArm", A(1), A(2)),
        "LHand": ("LForearm", A(2), A(3)),
        "LThigh": ("Waist", P(leg_x * 0.9, yc, hip_z), P(leg_x, yc, hip_z * 0.45)),
        "LLeg": ("LThigh", P(leg_x, yc, hip_z * 0.45), P(leg_x, yc, 0.03)),
        "LFoot": ("LLeg", P(leg_x, yc, 0.03), P(leg_x, foot_front, 0.01)),
    }
    # Tail: vertices well behind the torso (models face -Y, so behind is +Y).
    torso = (z > hip_z) & (z < arm_z) & (x < shoulder_x)
    depth = float(np.percentile(pts[torso, 1] - yc, 90)) if torso.sum() > 10 else float(hi[1] - yc)
    tail = pts[(pts[:, 1] > yc + 1.1 * depth) & (z < arm_z)]
    has_tail = wants_tail and len(tail) > 20
    if has_tail:
        tip_pt = tail[np.argmax(tail[:, 1])]
        root = tail[tail[:, 1] <= np.percentile(tail[:, 1], 15)]
        base = np.array([cx, yc + 0.8 * depth, float(np.median(root[:, 2]))])
        d = tip_pt - base
        along = (tail - base) @ d / max(float(d @ d), 1e-12)
        chain = [base]
        for f in (1 / 3, 2 / 3):
            sel = np.abs(along - f) < 0.12
            chain.append(tail[sel].mean(0) if sel.sum() else base + f * d)
        chain.append(tip_pt)
        parent = "Waist"
        for i in range(3):
            spec[f"Tail{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
            parent = f"Tail{i + 1}"
    for name, (parent, head, end) in list(spec.items()):
        if name[0] == "L" and name[1].isupper():
            rp = "R" + parent[1:] if parent and parent[0] == "L" and parent[1].isupper() else parent
            spec["R" + name[1:]] = (rp, Vector((2 * cx - head.x, head.y, head.z)), Vector((2 * cx - end.x, end.y, end.z)))
    info = {"arm_r": float(arm_r), "arm_z": round(float(arm_z), 2), "shoulder": round(float(shoulder_x / tip), 2),
            "neck_z": round(neck_z, 2), "tail": bool(has_tail), "straightened": straightened}
    return spec, info


def landmarks_quad(pts, wants_tail=False, wants_mane=False, tails=1):
    """Four-legged bones from the mesh (models face -Y). Each foot is the median of the lowest
    vertices in its quarter (front/hind, left/right); legs run up to the belly; the spine runs
    hips to shoulders; the neck and head follow the vertices ahead of and above the shoulders.
    Front legs use the arm names and hind legs the leg names, as rig.py's legs4 idle expects."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (hi[0] + lo[0]) / 2
    z = (pts[:, 2] - lo[2]) / h
    low = pts[z < 0.06]
    yc = float((low[:, 1].min() + low[:, 1].max()) / 2)  # between the front and hind feet
    # (not the median: front hooves can have far more vertices than hind ones)
    feet = {}
    for end, sel in (("front", low[:, 1] < yc), ("hind", low[:, 1] >= yc)):
        for side, sx in (("L", 1), ("R", -1)):
            q = low[sel & ((low[:, 0] - cx) * sx > 0)]
            feet[(end, side)] = (float(np.median(q[:, 0])), float(np.median(q[:, 1]))) if len(q) else (cx + sx * 0.15 * h, yc)
    front_y = (feet[("front", "L")][1] + feet[("front", "R")][1]) / 2
    hind_y = (feet[("hind", "L")][1] + feet[("hind", "R")][1]) / 2
    # Belly: the lowest body vertices between the legs (centre strip, between front and hind).
    third = (hind_y - front_y) / 3  # the middle third: no legs (at the ends), no mane or neck
    strip = (np.abs(pts[:, 0] - cx) < 0.15 * h) & (pts[:, 1] > front_y + third) & (pts[:, 1] < hind_y - third)
    belly = float(np.percentile(z[strip], 5)) if strip.sum() > 10 else 0.45
    back = float(np.percentile(z[strip], 95)) if strip.sum() > 10 else 0.75
    spine_z = (belly + back) / 2

    def P(x, y, fz):
        return Vector((x, y, lo[2] + fz * h))

    hip_z = belly + 0.25 * (back - belly)
    spec = {
        "Waist": (None, P(cx, hind_y, spine_z), P(cx, (hind_y + front_y) / 2, spine_z)),
        "Spine1": ("Waist", P(cx, (hind_y + front_y) / 2, spine_z), P(cx, front_y, spine_z)),
    }
    for (end, side), (fx, fy) in feet.items():
        names = ("Arm", "Forearm", "Hand") if end == "front" else ("Thigh", "Leg", "Foot")
        parent = "Spine1" if end == "front" else "Waist"
        top, knee = P(fx, fy, hip_z), P(fx, fy, belly * 0.5)
        ankle, toe = P(fx, fy, 0.06), P(fx, fy - 0.04 * h, 0.0)
        spec[side + names[0]] = (parent, top, knee)
        spec[side + names[1]] = (side + names[0], knee, ankle)
        spec[side + names[2]] = (side + names[1], ankle, toe)
    # Head: vertices ahead of the front legs and above the back line; neck from the shoulders.
    ahead = pts[(pts[:, 1] < front_y) & (z > back - 0.05)]
    if len(ahead) < 10:
        ahead = pts[pts[:, 1] < np.percentile(pts[:, 1], 10)]
    head_c = ahead.mean(0)
    head_top = ahead[np.argmax(ahead[:, 2])]
    neck_base = P(cx, front_y, back)
    head_base = Vector((cx, float(head_c[1]) + 0.3 * float(front_y - head_c[1]), float(head_c[2]) - 0.1 * h))
    spec["Neck"] = ("Spine1", neck_base, head_base)
    spec["Head"] = ("Neck", head_base, Vector((cx, float(head_c[1]), float(head_top[2]))))
    if wants_mane:
        # Mane: the flames/hair above the neck and front half of the back, as a 3-bone chain
        # (HairA1..3, a flick chain in rig.py) from the top of the neck to the mane's tip.
        mane = pts[(pts[:, 1] < (front_y + hind_y) / 2) & (z > back + 0.05)]
        if len(mane) > 20:
            tip = mane[np.argmax(mane[:, 2] - 0.3 * (mane[:, 1] - front_y))]
            base = np.array([cx, front_y, lo[2] + (back + 0.08) * h])
            d = tip - base
            along = (mane - base) @ d / max(float(d @ d), 1e-12)
            chain = [base]
            for f in (1 / 3, 2 / 3):
                sel = np.abs(along - f) < 0.12
                chain.append(mane[sel].mean(0) if sel.sum() else base + f * d)
            chain.append(tip)
            parent = "Neck"
            for i in range(3):
                spec[f"HairA{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
                parent = f"HairA{i + 1}"
    has_tail = False
    if wants_tail:
        tail = pts[(pts[:, 1] > hind_y + 0.05 * h) & (z > belly)]
        if len(tail) > 10 and tails > 1:
            # Several tails from one root (Tauros' three): split the tail vertices by the
            # direction they fan out in (side-to-side angle seen from behind), one chain each.
            has_tail = True
            base = np.array([cx, hind_y + 0.05 * h, lo[2] + back * h])
            ang = np.arctan2(tail[:, 0] - cx, tail[:, 2] - base[2])
            far = np.linalg.norm(tail - base, axis=1) > 0.5 * np.linalg.norm(tail - base, axis=1).max()
            edges = np.quantile(ang[far], np.linspace(0, 1, tails + 1))
            for t in range(tails):
                sel = (ang >= edges[t] - 1e-9) & (ang <= edges[t + 1] + 1e-9)
                vs = tail[sel]
                d = np.linalg.norm(vs - base, axis=1)
                tip = vs[np.argmax(d)]
                chain = [base]
                for f in (1 / 3, 2 / 3):
                    band = np.abs(d / d.max() - f) < 0.12
                    chain.append(vs[band].mean(0) if band.any() else base + f * (tip - base))
                chain.append(tip)
                parent, letter = "Waist", "ABC"[t]
                for i in range(3):
                    spec[f"Tail{letter}{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
                    parent = f"Tail{letter}{i + 1}"
        elif len(tail) > 10:
            has_tail = True
            tip = tail[np.argmax(tail[:, 1])]
            base = np.array([cx, hind_y + 0.05 * h, lo[2] + back * h])
            d = tip - base
            along = (tail - base) @ d / max(float(d @ d), 1e-12)
            chain = [base]
            for f in (1 / 3, 2 / 3):
                sel = np.abs(along - f) < 0.12
                chain.append(tail[sel].mean(0) if sel.sum() else base + f * d)
            chain.append(tip)
            parent = "Waist"
            for i in range(3):
                spec[f"Tail{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
                parent = f"Tail{i + 1}"
    info = {"belly": round(belly, 2), "back": round(back, 2), "tail": has_tail, "arm_r": 0.0,
            "straightened": False, "arm_z": 0.0, "neck_z": round(back, 2), "shoulder": 0.0}
    return spec, info


def landmarks_chain(pts, bins=5, long=False):
    """Long bodies (fish, seahorses, Steelix): one chain through the middle of the body along
    its long axis. The end toward the front or the top is the head (models face -Y). From the
    middle: Spine1..k + Head toward the head, Tail1..k toward the tail, so rig.py rocks the
    spine, nods the head and swishes the tail."""
    c = pts.mean(0)
    _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
    axis = vt[0]
    t = (pts - c) @ axis
    if axis @ np.array([0.0, -1.0, 0.6]) < 0:  # make +axis point to the head end
        axis, t = -axis, -t
    edges = np.linspace(t.min(), t.max(), bins + 1)  # few bones, like the games' fish rigs
    centres = []
    for a, b in zip(edges[:-1], edges[1:]):
        sel = (t >= a) & (t <= b)
        centres.append(pts[sel].mean(0) if sel.any() else c + axis * (a + b) / 2)
    centres = [pts[np.argmin(t)]] + centres + [pts[np.argmax(t)]]  # include both ends
    mid = len(centres) // 2
    spec = {"Waist": (None, Vector(centres[mid]), Vector(centres[mid + 1]))}
    parent, front = "Waist", centres[mid + 1:]
    for i in range(len(front) - 1):
        name = "Head" if i == len(front) - 2 else f"Spine{i + 1}"
        spec[name] = (parent, Vector(front[i]), Vector(front[i + 1]))
        parent = name
    parent, back = "Waist", centres[: mid + 1][::-1]
    for i in range(len(back) - 1):
        # A very long body (Steelix) is all spine: it rocks gently instead of swishing.
        name = f"Spine{20 + i}" if long else f"Tail{i + 1}"
        spec[name] = (parent, Vector(back[i]), Vector(back[i + 1]))
        parent = name
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0,
            "tail": True, "segments": len(centres) - 1}
    return spec, info


def landmarks_clam(pts):
    """A bivalve with a tongue (Shellder; models face -Y): the upper shell hinges at the back
    (a Lid bone: rig.py opens and shuts it, up and down only), the tongue is a 6-bone chain out of the front
    (TongueA1..6: rig.py flops it up and down), and the lower shell and body are the Waist."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx, cy, cz = (lo + hi) / 2
    tip = pts[np.argmin(pts[:, 1])]  # the tongue reaches furthest forward
    upper = pts[pts[:, 2] > cz + 0.2 * h]
    hinge = Vector((cx, hi[1] - 0.2 * (hi[1] - lo[1]), cz + 0.05 * h))
    lid_front = Vector((cx, float(upper[:, 1].min()) if len(upper) else lo[1], hi[2] - 0.2 * h))
    base = np.array([cx, cy - 0.1 * (hi[1] - lo[1]), tip[2]])
    d = tip - base
    along = (pts - base) @ d / max(float(d @ d), 1e-12)
    near = np.linalg.norm(np.cross(pts - base, d / np.linalg.norm(d)), axis=1) < 0.15 * h
    chain = [base]
    for f in np.linspace(0, 1, 7)[1:-1]:
        sel = near & (np.abs(along - f) < 0.1)
        chain.append(pts[sel].mean(0) if sel.sum() else base + f * d)
    chain.append(tip)
    spec = {
        "Waist": (None, Vector((cx, cy + 0.15 * (hi[1] - lo[1]), cz)), Vector((cx, cy - 0.05 * (hi[1] - lo[1]), cz))),
        "Lid": ("Waist", hinge, lid_front),
    }
    parent = "Waist"
    for i in range(6):
        spec[f"TongueA{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
        parent = f"TongueA{i + 1}"
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0, "tail": False,
            "clam": {"lo_z": float(lo[2]), "h": float(h), "base": [float(v) for v in base], "tip": [float(v) for v in tip]}}
    return spec, info


def clam_weights(rig, meshes, clam):
    """Shellder is rigid apart from its tongue, so weights come from the shape, not bone heat
    (which tied the lower shell to the lid and the tongue root): the tongue's vertices follow
    its chain, blended between neighbouring joints; the top of the shell follows the lid
    (Lid) with a short blend at the seam; everything else is the body (Waist)."""
    base, tip = np.array(clam["base"]), np.array(clam["tip"])
    d = tip - base
    length = float(np.linalg.norm(d))
    tongue = [f"TongueA{i + 1}" for i in range(6)]
    for o in meshes:
        for g in list(o.vertex_groups):
            o.vertex_groups.remove(g)
        groups = {n: o.vertex_groups.new(name=n) for n in ("Waist", "Lid", *tongue)}
        for v in o.data.vertices:
            p = np.array(o.matrix_world @ v.co)
            t = float((p - base) @ d) / (length * length)
            off = np.linalg.norm(np.cross(p - base, d / length))
            if t > 0.0 and off < 0.3 * clam["h"]:
                # Smooth along the tongue: blend the two joints whose centres bracket this point,
                # and ease in from the body over the first 15% so the root doesn't tear.
                f = min(t, 0.999) * 6 - 0.5
                k = int(np.clip(np.floor(f), 0, 5))
                w_next = float(np.clip(f - k, 0.0, 1.0)) if f >= 0 else 0.0
                into = min(t / 0.15, 1.0)
                groups[tongue[k]].add([v.index], into * (1.0 - w_next), "REPLACE")
                if w_next > 0 and k < 5:
                    groups[tongue[k + 1]].add([v.index], into * w_next, "REPLACE")
                if into < 1.0:
                    groups["Waist"].add([v.index], 1.0 - into, "REPLACE")
                continue
            zf = (p[2] - clam["lo_z"]) / clam["h"]
            lid = min(max((zf - 0.5) / 0.1, 0.0), 1.0)
            if lid > 0:
                groups["Lid"].add([v.index], lid, "REPLACE")
            if lid < 1:
                groups["Waist"].add([v.index], 1.0 - lid, "REPLACE")


def landmarks_hopper(pts, wants_tail=False, tail_bones=6):
    """A round body on two short legs (Poliwag, Tangela; models face -Y): feet are the lowest
    vertices left and right, hips sit where the body widens above the legs, Waist and Spine1
    run up through the body to a Head at the top, and an optional tail chain runs through the
    vertices behind the body."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (lo[0] + hi[0]) / 2
    z = (pts[:, 2] - lo[2]) / h
    low = pts[z < 0.05]
    feet = {}
    for side, sx in (("L", 1), ("R", -1)):
        q = low[(low[:, 0] - cx) * sx > 0]
        feet[side] = q.mean(0) if len(q) else np.array([cx + sx * 0.15 * h, (lo[1] + hi[1]) / 2, lo[2]])
    span = max(abs(feet["L"][0] - cx), abs(feet["R"][0] - cx)) + 0.08 * h
    widths = [(zz, np.abs(pts[(z >= zz) & (z < zz + 0.03), 0] - cx).max(initial=0)) for zz in np.arange(0.02, 0.6, 0.02)]
    hip_z = next((zz for zz, w in widths if w > 1.6 * span), 0.3)
    body = pts[z > hip_z]
    c = body.mean(0)
    yc = float(np.median(body[:, 1]))

    def P(x, y, fz):
        return Vector((x, y, lo[2] + fz * h))

    spec = {
        "Waist": (None, P(cx, yc, hip_z + 0.05), P(cx, yc, (hip_z + 1) / 2)),
        "Spine1": ("Waist", P(cx, yc, (hip_z + 1) / 2), P(cx, yc, 0.8)),
        "Head": ("Spine1", P(cx, yc, 0.8), P(cx, yc, 1.0)),
    }
    for side, f in feet.items():
        fx, fy = float(f[0]), float(f[1])
        spec[f"{side}Thigh"] = ("Waist", P(fx, fy, hip_z + 0.05), P(fx, fy, hip_z * 0.5))
        spec[f"{side}Leg"] = (f"{side}Thigh", P(fx, fy, hip_z * 0.5), P(fx, fy, 0.04))
        spec[f"{side}Foot"] = (f"{side}Leg", P(fx, fy, 0.04), P(fx, fy - 0.08 * h, 0.01))
    has_tail = False
    if wants_tail:
        depth = float(np.percentile(body[:, 1] - yc, 85))
        tail = pts[(pts[:, 1] > yc + 1.1 * depth) & (z > hip_z * 0.5)]
        if len(tail) > 20:
            has_tail = True
            tip_pt = tail[np.argmax(tail[:, 1])]
            base = np.array([cx, yc + 0.8 * depth, float(np.median(tail[:, 2]))])
            d = tip_pt - base
            along = (tail - base) @ d / max(float(d @ d), 1e-12)
            chain = [base]
            for fr in np.linspace(0, 1, tail_bones + 1)[1:-1]:
                sel = np.abs(along - fr) < 0.5 / tail_bones
                chain.append(tail[sel].mean(0) if sel.sum() else base + fr * d)
            chain.append(tip_pt)
            parent = "Waist"
            for i in range(tail_bones):
                spec[f"Tail{i + 1}"] = (parent, Vector(chain[i]), Vector(chain[i + 1]))
                parent = f"Tail{i + 1}"
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0,
            "tail": has_tail, "hip_z": round(float(hip_z), 2)}
    return spec, info


def landmarks_crab(meshes, pts):
    """Crabs (Krabby, Kingler; models face -Y). The body is the biggest piece around the middle.
    Each limb is a row of separate segment pieces (an exoskeleton): pieces above the body on a
    side make the arm and claw, pieces below make the legs. A limb's segments, ordered out from
    the body, become its bones (L/RArm, Forearm, Hand = claw; front leg L/RThigh, Leg, Foot;
    other legs L/RLegB<k>a..c), with every joint where two segments meet, and each segment is
    moved rigidly by its own bone (info["rigid"]), so no segment stretches or parts at a joint."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (lo[0] + hi[0]) / 2
    pieces = []  # (object name, vertex indices, world points)
    for o in meshes:
        for part in loose_parts(o):
            pieces.append((o.name, part, np.array([o.matrix_world @ o.data.vertices[i].co for i in part])))
    body = max(pieces, key=lambda t: len(t[1]) - 50 * abs(t[2].mean(0)[0] - cx) / h)
    bp = body[2]
    blo, bhi, bc = bp.min(0), bp.max(0), bp.mean(0)
    half = (bhi[0] - blo[0]) / 2

    def P(v):
        return Vector(tuple(float(c) for c in v))

    def gap(p, q):
        a_, b_ = p[:: max(1, len(p) // 200)], q[:: max(1, len(q) // 200)]
        d = np.linalg.norm(a_[:, None, :] - b_[None, :, :], axis=2)
        i, j = np.unravel_index(np.argmin(d), d.shape)
        return float(d[i, j]), (a_[i] + b_[j]) / 2

    spec = {
        "Waist": (None, P((cx, bc[1], blo[2])), P((cx, bc[1], bc[2]))),
        "Spine1": ("Waist", P((cx, bc[1], bc[2])), P((cx, bc[1], bhi[2]))),
    }
    rigid, info_legs, used = [], {}, set()

    def limb(segs, names, parent, rigid_=True):
        """segs: lists of pieces ordered out from the body -> chained bones (rigid weights for
        legs; arms keep smooth weights so the elbow stays joined to the upper arm)."""
        merged = [np.concatenate([t[2] for t in seg]) for seg in segs]
        joints = [gap(bp, merged[0])[1]]
        for k in range(1, len(merged)):
            joints.append(gap(merged[k - 1], merged[k])[1])
        far = merged[-1][np.argmax(np.linalg.norm(merged[-1] - joints[-1], axis=1))]
        joints.append(far)
        for k, name in enumerate(names[: len(merged)]):
            spec[name] = (parent, P(joints[k]), P(joints[k + 1]))
            parent = name
            for t in segs[k]:
                used.add(id(t))
                if rigid_:
                    rigid.append((t[0], t[1], name))

    def split3(ordered):
        n = len(ordered)
        if n <= 3:
            return [[t] for t in ordered]
        cut = [ordered[: n // 3 or 1], ordered[n // 3 or 1 : 2 * n // 3], ordered[2 * n // 3 :]]
        return [c for c in cut if c]

    for side, sx in (("L", 1), ("R", -1)):
        reach = lambda p: ((p[:, 0] - cx) * sx).max()
        mine = [t for t in pieces if t is not body and (t[2].mean(0)[0] - cx) * sx > 0.3 * half
                and reach(t[2]) > 1.05 * half and np.ptp(t[2], 0).max() > 0.04 * h]
        out_from_body = lambda t: gap(bp, t[2])[0] + 0.001 * np.linalg.norm(t[2].mean(0) - bc)
        # Arm: every piece above the body's middle on this side, small forearm segments included.
        upper = sorted([t for t in pieces if t is not body and (t[2].mean(0)[0] - cx) * sx > 0.3 * half
                        and t[2].mean(0)[2] > bc[2] - 0.08 * h], key=out_from_body)
        # Not arm: pieces sitting on the body within its width (Kingler's crown spikes, eyes).
        upper = [t for t in upper if (t[2].mean(0)[0] - cx) * sx > half * 0.6
                 and not (gap(bp, t[2])[0] < 0.01 * h and (t[2].mean(0)[0] - cx) * sx < 0.95 * half)]
        lower = [t for t in mine if t[2].mean(0)[2] <= bc[2] - 0.08 * h]
        if upper:
            claw = max(upper, key=lambda t: len(t[1]))
            rest = [t for t in upper if t is not claw]
            segs = ([rest[: max(1, len(rest) // 2)], rest[max(1, len(rest) // 2):]] if len(rest) > 1 else [rest]) + [[claw]]
            limb([s_ for s_ in segs if s_], (f"{side}Arm", f"{side}Forearm", f"{side}Hand"), "Spine1", rigid_=False)
            # The arm moves as one: every arm segment rides rigidly on the upper-arm bone, the
            # claw on the hand bone (a child of it), so lifting the arm lifts forearm and claw.
            for t in rest:
                rigid.append((t[0], t[1], f"{side}Arm"))
            rigid.append((claw[0], claw[1], f"{side}Hand"))
        # Legs: group touching pieces into whole legs, then order each leg's pieces outward.
        groups = list(range(len(lower)))
        def find(i):
            while groups[i] != i:
                i = groups[i]
            return i
        for i in range(len(lower)):
            for j in range(i + 1, len(lower)):
                if gap(lower[i][2], lower[j][2])[0] < 0.03 * h:
                    groups[find(i)] = find(j)
        legs = {}
        for i, t in enumerate(lower):
            legs.setdefault(find(i), []).append(t)
        info_legs[side] = len(legs)
        ordered_legs = sorted(legs.values(), key=lambda ts: np.concatenate([t[2] for t in ts]).mean(0)[1])
        for k, leg in enumerate(ordered_legs):  # front (-Y) first
            segs = split3(sorted(leg, key=out_from_body))
            names = (f"{side}Thigh", f"{side}Leg", f"{side}Foot") if k == 0 else tuple(f"{side}LegB{k}{c}" for c in "abc")
            limb(segs, names, "Waist")
    # Everything that isn't a limb (body, face, eyes, spikes) is one solid unit on the hips, so a
    # stepping leg or a swaying claw can't drag the face.
    for t in pieces:  # only what sits on the body; loose bits by a limb (elbow knobs) follow it
        if id(t) not in used and (t is body or gap(bp, t[2])[0] < 0.02 * h):
            rigid.append((t[0], t[1], "Waist"))
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0, "tail": False,
            "legs": info_legs, "rigid": rigid}
    return spec, info


def landmarks_bat(pts, four_wings=False, jaw=False):
    """Bats (Golbat, Crobat; models face -Y): the body is the narrow column in the middle; the
    rest out to each side is wing. A wing is L/RArm, Forearm, Hand from the body edge to the
    wingtip (rig.py flaps "wings"). With four_wings (Crobat) the wing vertices below the body's
    centre are a second wing, L/RFeelerW1..3 (flapped as one piece). With jaw (Golbat) a
    LowerJaw bone hinges the bottom half of the body."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (lo[0] + hi[0]) / 2
    x = np.abs(pts[:, 0] - cx)
    half = float(np.percentile(x[np.abs(pts[:, 2] - np.median(pts[:, 2])) < 0.1 * h], 50)) * 1.3
    body = pts[x <= half]
    bc = body.mean(0)
    blo, bhi = body.min(0), body.max(0)

    def P(v):
        return Vector(tuple(float(c) for c in v))

    spec = {"Waist": (None, P((cx, bc[1], blo[2])), P((cx, bc[1], bc[2]))),
            "Spine1": ("Waist", P((cx, bc[1], bc[2])), P((cx, bc[1], bhi[2])))}
    if jaw:
        # Pivot far behind the body at lower-body height: a small turn about it moves the lower
        # half almost straight up and down (a slide, not a forward curl).
        low_z = blo[2] + 0.3 * h
        spec["LowerJaw"] = ("Waist", P((cx, bhi[1] + 2.0 * h, low_z)), P((cx, blo[1], low_z)))

    def wing(vs, root, n):
        d = np.linalg.norm(vs - root, axis=1)
        tip = vs[np.argmax(d)]
        out = [root]
        for f in np.linspace(0, 1, n + 1)[1:-1]:
            band = np.abs(d / d.max() - f) < 0.5 / n
            out.append(vs[band].mean(0) if band.any() else root + f * (tip - root))
        return out + [tip]

    for side, sx in (("L", 1), ("R", -1)):
        mine = pts[(pts[:, 0] - cx) * sx > half]
        if not four_wings:  # feet stick out at the bottom too; wings are the upper part
            mine = mine[mine[:, 2] > lo[2] + 0.3 * h]
        groups = [("Arm", mine)]
        if four_wings:
            groups = [("Arm", mine[mine[:, 2] >= bc[2]]), ("FeelerW", mine[mine[:, 2] < bc[2]])]
        for kind, vs in groups:
            if len(vs) < 10:
                continue
            edge = vs[np.argsort((vs[:, 0] - cx) * sx)[: max(5, len(vs) // 50)]].mean(0)
            if kind == "Arm":  # five joints out to the tip: the last two flow (a flick chain)
                c = wing(vs, edge, 5)
                names = (f"{side}Arm", f"{side}Forearm", f"{side}Hand", f"{side}FeelerWT1", f"{side}FeelerWT2")
            else:
                c = wing(vs, edge, 3)
                names = tuple(f"{side}FeelerW{i}" for i in (1, 2, 3))
            parent = "Spine1"
            for i, name in enumerate(names):
                spec[name] = (parent, P(c[i]), P(c[i + 1]))
                parent = name
    # The upper wing's root line (shoulder → elbow) per side: what stands well above it near the
    # body is the head's (Crobat's ears), not the wing's.
    lines = {s: [list(map(float, spec[f"{s}Arm"][1])), list(map(float, spec[f"{s}Arm"][2]))] for s in "LR" if f"{s}Arm" in spec}
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0, "tail": False,
            "body_half": round(float(half / h), 2),
            "bat": {"cx": float(cx), "half": float(half), "mouth_z": float(bc[2]), "h": float(h), "arm_lines": lines}}
    return spec, info


def landmarks_tongue(pts, bones=8):
    """A long tongue held straight out of the mouth (Politoed; models face -Y): the thin rod in
    front of the face. From its tip (the most forward point) back, slices around the tip's
    height stay as thin as the tip until they reach the lips, where they widen: that's the root.
    A TongueA1..N chain (8 bones: enough joints for a smooth S-curve) runs root → tip through the middle of each slice band, off the head.
    Returns the bones and the region the tongue weights cover (see tongue_weights)."""
    lo, span = pts.min(0), np.ptp(pts, 0)
    tip = pts[np.argmin(pts[:, 1])]
    near = pts[(np.abs(pts[:, 2] - tip[2]) < 0.2 * span[2]) & (np.abs(pts[:, 0] - tip[0]) < 0.25 * span[0])]
    step = span[1] / 30
    rod_ext, root_y = [], None  # the tongue's thickness along the way (the lips widen gradually)
    for k in range(30):
        y0 = tip[1] + k * step
        s = near[(near[:, 1] >= y0) & (near[:, 1] < y0 + step)]
        if len(s) < 3:
            continue
        z_ext = float(np.ptp(s[:, 2]))
        if len(rod_ext) >= 3 and z_ext > 2.2 * float(np.median(rod_ext)):
            root_y = y0
            break
        rod_ext.append(z_ext)
    if root_y is None:
        return {}, None
    rod = near[near[:, 1] < root_y]
    d = rod[:, 1] - tip[1]  # 0 at the tip
    joints = []
    for f in np.linspace(1, 0, bones + 1):  # root (f = 1) to tip (f = 0)
        band = np.abs(d / d.max() - f) < 0.5 / bones
        joints.append(rod[band].mean(0) if band.any() else tip + f * (rod.mean(0) - tip))
    joints[-1] = tip
    spec, parent = {}, "Head"
    for i in range(bones):
        name = f"TongueA{i + 1}"
        spec[name] = (parent, Vector(tuple(float(c) for c in joints[i])), Vector(tuple(float(c) for c in joints[i + 1])))
        parent = name
    region = {"root_y": float(root_y), "tip": [float(c) for c in tip], "z": 0.2 * float(span[2]),
              "x": 0.25 * float(span[0]), "blend": float(step), "joints": [[float(c) for c in j] for j in joints]}
    return spec, region


def tongue_weights(meshes, region):
    """The tongue moves only with its own chain: each tongue vertex shares its weight between the
    two nearest TongueA bones by where it sits along the chain, and the stretch just behind the
    root (the lips) blends from the head into the first bone, so the mouth doesn't tear."""
    joints = [np.array(j) for j in region["joints"]]
    n = len(joints) - 1
    names = [f"TongueA{i + 1}" for i in range(n)]
    tip = np.array(region["tip"])
    moved = 0
    for o in meshes:
        groups = {nm: (o.vertex_groups.get(nm) or o.vertex_groups.new(name=nm)) for nm in names}
        head = o.vertex_groups.get("Head") or o.vertex_groups.new(name="Head")
        for v in o.data.vertices:
            p = np.array(o.matrix_world @ v.co)
            if abs(p[2] - tip[2]) > region["z"] or abs(p[0] - tip[0]) > region["x"]:
                continue
            behind = p[1] - region["root_y"]  # > 0: behind the root, in the lips
            if behind > region["blend"]:
                continue
            best, at = 1e18, 0.0
            for i in range(n):
                a, b = joints[i], joints[i + 1]
                ab = b - a
                t = float(np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0, 1))
                dist = float(np.linalg.norm(a + t * ab - p))
                if dist < best:
                    best, at = dist, i + t
            x = at - 0.5  # bone centres sit at k + 0.5; past the first or last centre: that bone only
            k = int(np.clip(np.floor(x), 0, n - 1))
            f = 0.0 if x <= 0 or x >= n - 1 else float(x - k)
            shares = {names[k]: 1.0 - f}
            if f > 0 and k + 1 < n:
                shares[names[k + 1]] = f
            lip = max(0.0, behind) / region["blend"]  # 0 at the root, 1 at the lips' end
            for g in o.vertex_groups:
                g.remove([v.index])
            for nm, s in shares.items():
                if s * (1 - lip) > 1e-4:
                    groups[nm].add([v.index], s * (1 - lip), "REPLACE")
            if lip > 0:
                head.add([v.index], lip, "REPLACE")
            moved += 1
    return moved


def landmarks_plesio(pts):
    """A long-necked swimmer (Lapras; models face -Y): the shell/body in the middle; the neck
    and head rise from its front (Neck1..3, Head); wide flippers to each side, front ones as
    L/RArm, Forearm, Hand (rig.py sculls "fins") and back ones as L/RFeelerF1..2; a short tail
    behind (Tail1..2)."""
    lo, hi = pts.min(0), pts.max(0)
    h = hi[2] - lo[2]
    cx = (lo[0] + hi[0]) / 2
    z = (pts[:, 2] - lo[2]) / h
    x = pts[:, 0] - cx
    shell = pts[(z > 0.35) & (z < 0.6)]
    half = float(np.percentile(np.abs(shell[:, 0] - cx), 97))
    core = pts[np.abs(x) <= half]
    yc = float(np.median(core[:, 1]))
    body_lo_y, body_hi_y = np.percentile(core[:, 1], [15, 97])
    mid_z = lo[2] + 0.3 * h

    def P(v):
        return Vector(tuple(float(c) for c in v))

    def chain(vs, root, n):
        d = np.linalg.norm(vs - root, axis=1)
        tip = vs[np.argmax(d)]
        out = [root]
        for f in np.linspace(0, 1, n + 1)[1:-1]:
            band = np.abs(d / d.max() - f) < 0.5 / n
            out.append(vs[band].mean(0) if band.any() else root + f * (tip - root))
        return out + [tip]

    spec = {"Waist": (None, P((cx, body_hi_y, mid_z)), P((cx, yc, mid_z))),
            "Spine1": ("Waist", P((cx, yc, mid_z)), P((cx, body_lo_y, mid_z)))}
    neck = pts[(pts[:, 1] < body_lo_y) & (z > 0.3) & (np.abs(x) < half)]
    if len(neck) > 20:
        root = np.array([cx, body_lo_y, mid_z + 0.1 * h])
        c = chain(neck, root, 4)
        parent = "Spine1"
        for i, name in enumerate(("Neck1", "Neck2", "Neck3", "Head")):
            spec[name] = (parent, P(c[i]), P(c[i + 1]))
            parent = name
    tail = pts[(pts[:, 1] > body_hi_y) & (np.abs(x) < half)]
    if len(tail) > 20:
        c = chain(tail, np.array([cx, body_hi_y, mid_z]), 2)
        spec["Tail1"] = ("Waist", P(c[0]), P(c[1]))
        spec["Tail2"] = ("Tail1", P(c[1]), P(c[2]))
    for side, sx in (("L", 1), ("R", -1)):
        mine = pts[x * sx > half]
        for front in (True, False):
            vs = mine[(mine[:, 1] < yc) == front]
            if len(vs) < 20:
                continue
            root = vs[np.argmin(np.abs(vs[:, 0] - cx))]
            if front:
                c = chain(vs, root, 3)
                names = (f"{side}Arm", f"{side}Forearm", f"{side}Hand")
            else:
                c = chain(vs, root, 2)
                names = (f"{side}FeelerF1", f"{side}FeelerF2")
            parent = "Spine1" if front else "Waist"
            for i, name in enumerate(names):
                spec[name] = (parent, P(c[i]), P(c[i + 1]))
                parent = name
    info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0, "tail": True,
            "half": round(float(half / h), 2)}
    return spec, info


def soft_weights(rig, co, keep=3):
    """Fallback when bone heat fails: inverse-distance blend of the nearest bones (smooth, not
    one rigid bone per vertex)."""
    found = []
    for b in rig.data.bones:
        a, c = rig.matrix_world @ b.head_local, rig.matrix_world @ b.tail_local
        ab = c - a
        t = max(0.0, min(1.0, (co - a).dot(ab) / max(ab.dot(ab), 1e-12)))
        found.append(((co - (a + ab * t)).length, b.name))
    found.sort()
    near = found[:keep]
    w = [1.0 / max(d, 1e-6) ** 4 for d, _ in near]
    total = sum(w)
    return [(name, wi / total) for (_, name), wi in zip(near, w)]


def smooth(o):
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
    bpy.ops.object.vertex_group_smooth(group_select_mode="ALL", factor=0.5, repeat=2)
    bpy.ops.object.mode_set(mode="OBJECT")


def weld_all(meshes, size, tol=1e-4):
    """Seam vertices are duplicated per UV island and per mesh piece. Every vertex at the same
    world position gets the same averaged weights, so no seam can open when bones move."""
    q = size * tol
    spots = defaultdict(list)
    for o in meshes:
        for v in o.data.vertices:
            p = o.matrix_world @ v.co
            spots[(round(p.x / q), round(p.y / q), round(p.z / q))].append((o, v))
    welded = 0
    for group in spots.values():
        if len(group) < 2:
            continue
        total = defaultdict(float)
        for o, v in group:
            for g in v.groups:
                total[o.vertex_groups[g.group].name] += g.weight / len(group)
        for o, v in group:
            for vg in o.vertex_groups:
                if vg.name not in total:
                    vg.remove([v.index])
            for name, w in total.items():
                vg = o.vertex_groups.get(name) or o.vertex_groups.new(name=name)
                vg.add([v.index], w, "REPLACE")
        welded += len(group)
    return welded


def loose_parts(o):
    """Connected vertex sets of a mesh (index lists)."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.verts.ensure_lookup_table()
    seen, parts = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        stack, part = [v], []
        seen.add(v.index)
        while stack:
            u = stack.pop()
            part.append(u.index)
            for e in u.link_edges:
                w = e.other_vert(u)
                if w.index not in seen:
                    seen.add(w.index)
                    stack.append(w)
        parts.append(part)
    bm.free()
    return parts


def seg_dist(p, a, b):
    ab = b - a
    t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.dot(ab), 1e-12)))
    return (p - (a + ab * t)).length


def confine_arms(rig, meshes, radius, arm_r):
    """Arm bones may only move the arm: a vertex farther than `radius` from its side's arm
    bones (head flaps, hair, a face, the body's shoulders) gives its arm weight to the nearest
    body bone instead, so lowering the arms can't drag or warp anything else."""
    bones = {b.name: (rig.matrix_world @ b.head_local, rig.matrix_world @ b.tail_local) for b in rig.data.bones}
    body = [n for n in ("Waist", "Spine1", "Neck", "Head") if n in bones]
    mid_x = bones["Spine1"][0].x
    # The arm's own thickness: how far its clearly-arm vertices (mostly arm-weighted) sit from
    # the arm bones. The boundary is a generous multiple of that.
    near = []
    for o in meshes:
        for v in o.data.vertices:
            p = o.matrix_world @ v.co
            for side in "LR":
                arm = [n for n in (f"{side}Arm", f"{side}Forearm", f"{side}Hand") if o.vertex_groups.get(n)]
                w = sum(g.weight for g in v.groups if o.vertex_groups[g.group].name in arm)
                if w > 0.5:
                    near.append(min(seg_dist(p, *bones[n]) for n in arm))
    if near:
        # The arm's outer surface, not its median: a short fat arm (Snorlax) is mostly surface.
        radius = max(radius, 1.4 * float(np.percentile(near, 90)))
    moved = 0
    for o in meshes:
        # Per loose piece: mostly arm -> it all stays arm (fingertips); mostly not -> none of it
        # may follow the arm (Hitmontop's head flaps); in between -> decide by distance.
        verdict = {}
        for part in loose_parts(o):
            arm_w = total = 0.0
            for i in part:
                for g in o.data.vertices[i].groups:
                    total += g.weight
                    if o.vertex_groups[g.group].name[1:] in ("Arm", "Forearm", "Hand"):
                        arm_w += g.weight
            share = arm_w / total if total else 0.0
            rule = "keep" if share >= 0.5 else "strip" if share < 0.25 else "distance"
            xs = [(o.matrix_world @ o.data.vertices[i].co).x - mid_x for i in part]
            if len(part) > 0.5 * len(o.data.vertices) or (rule == "keep" and min(xs) < 0 < max(xs)):
                rule = "distance"  # a piece across the middle (body, head) is never all arm
            for i in part:
                verdict[i] = rule
        for v in o.data.vertices:
            if verdict.get(v.index) == "keep":
                continue
            p = o.matrix_world @ v.co
            for side in "LR":
                arm = [n for n in (f"{side}Arm", f"{side}Forearm", f"{side}Hand") if o.vertex_groups.get(n)]
                w_arm = 0.0
                for n in arm:
                    g = o.vertex_groups[n]
                    try:
                        w_arm += g.weight(v.index)
                    except RuntimeError:
                        continue
                if w_arm <= 0:
                    continue
                closest = min(arm, key=lambda n: seg_dist(p, *bones[n]))
                a, b = bones[closest]
                ab = b - a
                t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.dot(ab), 1e-12)))
                above = p.z - (a + ab * t).z > 1.5 * arm_r  # heads, hair, flaps sit above the arm
                if verdict.get(v.index) != "strip" and not above and seg_dist(p, a, b) <= radius:
                    continue
                for n in arm:
                    o.vertex_groups[n].remove([v.index])
                to = min(body, key=lambda n: seg_dist(p, *bones[n]))
                g = o.vertex_groups.get(to) or o.vertex_groups.new(name=to)
                try:
                    w_arm += g.weight(v.index)
                except RuntimeError:
                    pass
                g.add([v.index], w_arm, "REPLACE")
                moved += 1
    return moved


def confine_chain(meshes, prefix, to="Waist"):
    """Bones of a chain (Shellder's tongue, FeelerT*) may only move the pieces that are mostly
    that chain: any other piece (the shell around the tongue's root) gives its chain weight to
    `to`, so it can't be dragged along."""
    moved = 0
    for o in meshes:
        chain = [g for g in o.vertex_groups if g.name.startswith(prefix)]
        if not chain:
            continue
        names = {g.index for g in chain}
        for part in loose_parts(o):
            share = total = 0.0
            for i in part:
                for g in o.data.vertices[i].groups:
                    total += g.weight
                    share += g.weight if g.group in names else 0.0
            if total and share / total >= 0.5:
                continue
            target = o.vertex_groups.get(to) or o.vertex_groups.new(name=to)
            for i in part:
                w = sum(g.weight for g in o.data.vertices[i].groups if g.group in names)
                if w <= 0:
                    continue
                for g in chain:
                    g.remove([i])
                try:
                    w += target.weight(i)
                except RuntimeError:
                    pass
                target.add([i], w, "REPLACE")
                moved += 1
    return moved


def confine_legs_below(meshes, top_z, to="Waist"):
    """Feet only (Tangela): leg bones may only move vertices below `top_z` (world height), so a
    shuffling foot turns at the ankle and leaves the round body above it alone."""
    legs = ("LThigh", "LLeg", "LFoot", "RThigh", "RLeg", "RFoot")
    moved = 0
    for o in meshes:
        groups = [o.vertex_groups.get(n) for n in legs if o.vertex_groups.get(n)]
        if not groups:
            continue
        idx = {g.index for g in groups}
        target = o.vertex_groups.get(to) or o.vertex_groups.new(name=to)
        for v in o.data.vertices:
            if (o.matrix_world @ v.co).z < top_z:
                continue
            w = sum(g.weight for g in v.groups if g.group in idx)
            if w <= 0:
                continue
            for g in groups:
                g.remove([v.index])
            try:
                w += target.weight(v.index)
            except RuntimeError:
                pass
            target.add([v.index], w, "REPLACE")
            moved += 1
    return moved


def merge_group(meshes, src_name, dst_name):
    """Add one bone's weights to another's and empty the first (the two then move as one)."""
    for o in meshes:
        src = o.vertex_groups.get(src_name)
        if src is None:
            continue
        dst = o.vertex_groups.get(dst_name) or o.vertex_groups.new(name=dst_name)
        for v in o.data.vertices:
            w = next((g.weight for g in v.groups if g.group == src.index), 0.0)
            if w <= 0:
                continue
            try:
                w += dst.weight(v.index)
            except RuntimeError:
                pass
            dst.add([v.index], w, "REPLACE")
        src.remove([v.index for v in o.data.vertices])


def find_pendulum(meshes, lo, h):
    """Hypno's pendulum: the small loose parts hanging below its feet (string and disc)."""
    found = {}
    for o in meshes:
        for part in loose_parts(o):
            p = np.array([o.matrix_world @ o.data.vertices[i].co for i in part])
            if (p[:, 2].max() - lo[2]) / h < 0.26 and np.ptp(p[:, 1]) < 0.02 * h:
                found.setdefault(o.name, []).extend(part)
    return found



report = {}
for dex in IDS:
    clear()
    bpy.ops.import_scene.gltf(filepath=f"{ROOT}/.cache/pokemon3d/originals/{dex}.glb")
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if has(dex, "merge_seams"):
        # The rip is cut into panels along its seams (Lapras: thousands of open edges), which
        # shows as hairlines. Weld the overlapping vertices into one surface (texture
        # coordinates are per face, so the texture is kept) and smooth the shading across the
        # old seams, keeping truly sharp edges (spikes) sharp.
        merged = 0
        for o in meshes:
            bm_ = bmesh.new()
            bm_.from_mesh(o.data)
            n0 = len(bm_.verts)
            bmesh.ops.remove_doubles(bm_, verts=bm_.verts, dist=1e-4 * max(o.dimensions))
            merged += n0 - len(bm_.verts)
            bm_.to_mesh(o.data)
            bm_.free()
            bpy.context.view_layer.objects.active = o
            o.select_set(True)
            try:
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
            except RuntimeError:
                pass
            o.data.shade_smooth()
            o.data.set_sharp_from_angle(angle=1.05)
        info_merged = merged
    pts = np.concatenate([np.array([o.matrix_world @ v.co for v in o.data.vertices]) for o in meshes])
    pendulum = find_pendulum(meshes, pts.min(0), np.ptp(pts[:, 2])) if has(dex, "pendulum") else {}
    if pendulum:
        keep = [np.array([o.matrix_world @ v.co for v in o.data.vertices if v.index not in set(pendulum.get(o.name, []))]) for o in meshes]
        pts = np.concatenate([k for k in keep if len(k)])
    if CFG["plan"][str(dex)] == "plesio":
        spec, info = landmarks_plesio(pts)
    elif CFG["plan"][str(dex)] == "bat":
        spec, info = landmarks_bat(pts, has(dex, "four_wings"), has(dex, "jaw"))
    elif CFG["plan"][str(dex)] == "crab":
        spec, info = landmarks_crab(meshes, pts)
    elif CFG["plan"][str(dex)] == "hopper":
        spec, info = landmarks_hopper(pts, has(dex, "tail"))
    elif CFG["plan"][str(dex)] == "clam":
        spec, info = landmarks_clam(pts)
    elif CFG["plan"][str(dex)] == "chain":
        spec, info = landmarks_chain(pts, 9 if has(dex, "long") else 5, has(dex, "long"))
    elif CFG["plan"][str(dex)] == "quad":
        spec, info = landmarks_quad(pts, has(dex, "tail"), has(dex, "mane"), 3 if has(dex, "three_tails") else 1)
    else:
        spec, info = landmarks(pts, has(dex, "tail"), has(dex, "big_head"))
    if has(dex, "vine_arms"):
        # Long vine arms (Tangrowth): replace each 3-bone arm with a 7-bone chain along the same
        # line (L/RFeelerV1..7, a long flick chain in rig.py: it flows like a ribbon).
        for side in "LR":
            line = [spec[f"{side}Arm"][1], spec[f"{side}Arm"][2], spec[f"{side}Forearm"][2], spec[f"{side}Hand"][2]]
            seg = [(line[i + 1] - line[i]).length for i in range(3)]
            total = sum(seg)

            def at(t):
                d = t * total
                for i in range(3):
                    if d <= seg[i] or i == 2:
                        return line[i].lerp(line[i + 1], min(d / max(seg[i], 1e-9), 1.0))
                    d -= seg[i]

            for b in ("Arm", "Forearm", "Hand"):
                del spec[f"{side}{b}"]
            parent = "Spine1"
            for i in range(7):
                spec[f"{side}FeelerV{i + 1}"] = (parent, at(i / 7), at((i + 1) / 7))
                parent = f"{side}FeelerV{i + 1}"
    if pendulum:
        # Move it into the right hand (the rip lost the grip): string top at the fingertip.
        grip = spec["RHand"][2]
        pv = [(o, i) for o in meshes for i in pendulum.get(o.name, [])]
        world = [o.matrix_world @ o.data.vertices[i].co for o, i in pv]
        top = max(world, key=lambda p: p.z)
        bottom = min(p.z for p in world)
        shift = grip - Vector((top.x, top.y, top.z))
        for (o, i), p in zip(pv, world):
            o.data.vertices[i].co = o.matrix_world.inverted() @ (p + shift)
        length = top.z - bottom
        spec["Pendulum1"] = ("RHand", grip, grip - Vector((0, 0, length * 0.8)))
        spec["Pendulum2"] = ("Pendulum1", grip - Vector((0, 0, length * 0.8)), grip - Vector((0, 0, length)))
        info["pendulum_verts"] = len(pv)
    manual_ = CFG.get("manual", {}).get(str(dex))
    if manual_ and manual_.get("fill_holes"):
        # Close the generated mesh's small gaps; new faces copy texture coordinates from the
        # surface around them, so they take its colour.
        for o in meshes:
            bm_ = bmesh.new()
            bm_.from_mesh(o.data)
            bmesh.ops.remove_doubles(bm_, verts=bm_.verts, dist=1e-4 * max(o.dimensions))
            uvl = bm_.loops.layers.uv.active
            new = bmesh.ops.holes_fill(bm_, edges=[e for e in bm_.edges if e.is_boundary], sides=64)["faces"]
            newset = set(new)
            for f in new:
                for loop in f.loops:
                    src = next((l for l in loop.vert.link_loops if l.face not in newset), None)
                    if src is not None and uvl is not None:
                        loop[uvl].uv = src[uvl].uv
            bm_.to_mesh(o.data)
            bm_.free()
            o.data.update()
        pts = np.concatenate([np.array([o.matrix_world @ v.co for v in o.data.vertices]) for o in meshes])
    if manual_:
        # Hand-placed bones (generated models: one fused, fragmented surface the landmark
        # builders misread). Positions are fractions of the model's bounds (x, depth, height).
        lo_, span_ = pts.min(0), np.ptp(pts, 0)
        F = lambda f: Vector(tuple(float(v) for v in lo_ + np.array(f) * span_))
        spec = {name: (par, F(hd), F(tl)) for name, (par, hd, tl) in manual_["bones"].items()}
        info = {"arm_r": 0.0, "straightened": False, "arm_z": 0.0, "neck_z": 0.0, "shoulder": 0.0,
                "tail": False, "manual": True}
    tongue = None
    if has(dex, "tongue"):
        tongue_spec, tongue = landmarks_tongue(pts)
        spec.update(tongue_spec)
        info["tongue"] = bool(tongue)
    pads = {}
    if has(dex, "shoulder_pads"):
        # Round yellow shoulder pads (Magmar), part of the body mesh: found by texture colour
        # near each arm's root. The pad stays with the body, and the shoulder joint goes where
        # pad meets arm, so the arm swings down out of the pad instead of levering it up.
        h_ = float(np.ptp(pts[:, 2]))
        cx_ = float((pts[:, 0].min() + pts[:, 0].max()) / 2)
        def colour(o):
            node = next((n for n in o.active_material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None) if o.active_material else None
            if node is None:
                return None
            w_, hh = node.image.size
            px = np.array(node.image.pixels[:]).reshape(hh, w_, 4)
            uv = o.data.uv_layers.active.data
            col = np.zeros((len(o.data.vertices), 3))
            for poly in o.data.polygons:
                for li in poly.loop_indices:
                    u_, v_ = uv[li].uv
                    col[o.data.loops[li].vertex_index] = px[int((v_ % 1) * (hh - 1)), int((u_ % 1) * (w_ - 1)), :3]
            return col
        for side, sx in (("L", 1), ("R", -1)):
            root = np.array(spec[f"{side}Arm"][1])
            band = []
            for o in meshes:
                col = colour(o)
                if col is None:
                    continue
                for v in o.data.vertices:
                    p_ = np.array(o.matrix_world @ v.co)
                    if (p_[0] - cx_) * sx > 0 and abs(p_[2] - root[2]) < 0.06 * h_:
                        r_, g_, b_ = col[v.index]
                        band.append(((p_[0] - cx_) * sx, r_ > 0.6 and g_ > 0.55 and b_ < 0.6 and g_ > 0.65 * r_))
            yellow = [x for x, y in band if y]
            if not yellow:
                continue
            cut = float(np.percentile(yellow, 98))  # where the pad ends and the arm begins
            for o in meshes:
                for v in o.data.vertices:
                    p_ = np.array(o.matrix_world @ v.co)
                    x_ = (p_[0] - cx_) * sx
                    if 0.3 * cut < x_ < cut and abs(p_[2] - root[2]) < 0.14 * h_:
                        pads.setdefault(side, []).append((o.name, v.index))
            parent, _, tail_ = spec[f"{side}Arm"]
            spec[f"{side}Arm"] = (parent, Vector((cx_ + sx * cut, root[1], root[2])), tail_)
        info["pads"] = {k: len(v) for k, v in pads.items()}
    arm = bpy.data.armatures.new("Armature")
    rig = bpy.data.objects.new("Armature", arm)
    bpy.context.scene.collection.objects.link(rig)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (_, head, tail) in spec.items():
        b = arm.edit_bones.new(name)
        b.head, b.tail = head, tail
    for name, (parent, _, _) in spec.items():
        if parent:
            arm.edit_bones[name].parent = arm.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    if manual_:
        for o in meshes:  # parent with empty groups; soft distance weights below fill them
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            rig.select_set(True)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.parent_set(type="ARMATURE_NAME")
    else:
        # Bone heat fails on rips (split seams, loose parts), so weight a cleaned proxy: all meshes
        # joined, doubles merged. Then each real mesh copies the proxy's weights by nearest face.
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.duplicate()
        copies = list(bpy.context.selected_objects)
        bpy.context.view_layer.objects.active = copies[0]
        if len(copies) > 1:
            bpy.ops.object.join()
        proxy = bpy.context.view_layer.objects.active
        bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.remove_doubles(threshold=float(np.ptp(pts, 0).max()) * 2e-3)
        bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        proxy.select_set(True)
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
        proxy_empty = sum(1 for v in proxy.data.vertices if not v.groups)
        for o in meshes:
            bpy.ops.object.select_all(action="DESELECT")
            o.select_set(True)
            rig.select_set(True)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.parent_set(type="ARMATURE_NAME")
            dt = o.modifiers.new("weights", "DATA_TRANSFER")
            dt.object = proxy
            dt.use_vert_data = True
            dt.data_types_verts = {"VGROUP_WEIGHTS"}
            dt.vert_mapping = "POLYINTERP_NEAREST"
            dt.layers_vgroup_select_src = "ALL"
            dt.layers_vgroup_select_dst = "NAME"
            bpy.context.view_layer.objects.active = o
            bpy.ops.object.modifier_move_to_index(modifier="weights", index=0)
            bpy.ops.object.modifier_apply(modifier="weights")
        bpy.data.objects.remove(proxy)
        info["proxy_unweighted"] = proxy_empty
    fixed = 0
    for o in meshes:
        for v in o.data.vertices:
            if not any(g.weight > 1e-4 for g in v.groups):
                for name, w in soft_weights(rig, o.matrix_world @ v.co):
                    group = o.vertex_groups.get(name) or o.vertex_groups.new(name=name)
                    group.add([v.index], w, "REPLACE")
                fixed += 1
        smooth(o)
    arm_r = info.pop("arm_r")
    if manual_:
        info["confined"] = 0
        lo_, span_ = pts.min(0), np.ptp(pts, 0)
        for prefix, b0, b1 in manual_.get("strip_boxes", []):
            box_lo, box_hi = lo_ + np.array(b0) * span_, lo_ + np.array(b1) * span_
            for o in meshes:
                strip = [g for g in o.vertex_groups if g.name.startswith(prefix)]
                if not strip:
                    continue
                waist = o.vertex_groups.get("Waist") or o.vertex_groups.new(name="Waist")
                ids = {g.index for g in strip}
                for v in o.data.vertices:
                    p_ = np.array(o.matrix_world @ v.co)
                    if not ((p_ >= box_lo).all() and (p_ <= box_hi).all()):
                        continue
                    w = sum(g.weight for g in v.groups if g.group in ids)
                    if w <= 0:
                        continue
                    for g in strip:
                        g.remove([v.index])
                    try:
                        w += waist.weight(v.index)
                    except RuntimeError:
                        pass
                    waist.add([v.index], w, "REPLACE")
        for bone, b0, b1 in manual_.get("rigid_boxes", []):  # props held in a hand (Mr. Rime's cane)
            box_lo, box_hi = lo_ + np.array(b0) * span_, lo_ + np.array(b1) * span_
            for o in meshes:
                idx = [v.index for v in o.data.vertices
                       if (np.array(o.matrix_world @ v.co) >= box_lo).all() and (np.array(o.matrix_world @ v.co) <= box_hi).all()]
                for g in list(o.vertex_groups):
                    g.remove(idx)
                (o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)).add(idx, 1.0, "REPLACE")
        for bone, b0, b1 in manual_.get("rigid_boxes_late", []):
            box_lo, box_hi = lo_ + np.array(b0) * span_, lo_ + np.array(b1) * span_
            for o in meshes:
                idx = [v.index for v in o.data.vertices
                       if (np.array(o.matrix_world @ v.co) >= box_lo).all() and (np.array(o.matrix_world @ v.co) <= box_hi).all()]
                for g in list(o.vertex_groups):
                    g.remove(idx)
                (o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)).add(idx, 1.0, "REPLACE")
        for bone, b0, b1, kind in manual_.get("colour_rigid", []):
            # Parts picked by texture colour inside a box (Perrserker's white beard and pink
            # mouth): they ride solidly on `bone`, so they keep their shape and never smear.
            box_lo, box_hi = lo_ + np.array(b0) * span_, lo_ + np.array(b1) * span_
            for o in meshes:
                node = next((n for n in o.active_material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None) if o.active_material else None
                if node is None:
                    continue
                iw, ih = node.image.size
                px_ = np.array(node.image.pixels[:]).reshape(ih, iw, 4)[..., :3]
                uvd = o.data.uv_layers.active.data
                col = np.zeros((len(o.data.vertices), 3))
                for poly in o.data.polygons:
                    for li in poly.loop_indices:
                        u_, v_ = uvd[li].uv
                        col[o.data.loops[li].vertex_index] = px_[int((v_ % 1) * (ih - 1)), int((u_ % 1) * (iw - 1))]
                r_, g_, b_ = col[:, 0], col[:, 1], col[:, 2]
                lum = col.mean(1)
                match = {"white": (lum > 0.7) & (np.abs(r_ - b_) < 0.12),
                         "pink": (r_ > g_ + 0.12) & (r_ > b_ + 0.02)}[kind]
                idx = [v.index for v in o.data.vertices if match[v.index]
                       and (np.array(o.matrix_world @ v.co) >= box_lo).all() and (np.array(o.matrix_world @ v.co) <= box_hi).all()]
                for g in list(o.vertex_groups):
                    g.remove(idx)
                (o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)).add(idx, 1.0, "REPLACE")
                info.setdefault("colour_rigid", 0)
                info["colour_rigid"] += len(idx)
        for bone, at, limit in manual_.get("rigid_pieces", []):
            # A prop that is its own connected piece (Perrserker's dagger): the whole piece
            # containing the vertex nearest `at` rides on `bone`, nothing else does.
            target = lo_ + np.array(at) * span_
            for o in meshes:
                bm_ = bmesh.new()
                bm_.from_mesh(o.data)
                bm_.verts.ensure_lookup_table()
                W = np.array([o.matrix_world @ v.co for v in bm_.verts])
                start = int(np.argmin(np.linalg.norm(W - target, axis=1)))
                seen_, stack_ = {start}, [bm_.verts[start]]
                while stack_:
                    u = stack_.pop()
                    for e in u.link_edges:
                        x = e.other_vert(u)
                        if x.index not in seen_ and np.linalg.norm(W[x.index] - target) < limit * span_.max():
                            seen_.add(x.index)
                            stack_.append(x)
                bm_.free()
                idx = sorted(seen_)
                for g in list(o.vertex_groups):
                    g.remove(idx)
                (o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)).add(idx, 1.0, "REPLACE")
                info.setdefault("rigid_piece_verts", 0)
                info["rigid_piece_verts"] += len(idx)
    else:
        info["confined"] = confine_arms(rig, meshes, arm_r * 1.5, arm_r) if CFG["plan"][str(dex)] == "biped" else 0
    for o in meshes:
        idx = pendulum.get(o.name, [])
        if idx:
            for g in o.vertex_groups:
                g.remove(idx)
            (o.vertex_groups.get("Pendulum1") or o.vertex_groups.new(name="Pendulum1")).add(idx, 1.0, "REPLACE")
    if CFG["plan"][str(dex)] == "clam":
        clam_weights(rig, meshes, info.pop("clam"))
    if has(dex, "rigid_head"):
        # A big head (Slowking's, crown and all) is one solid piece: the neck bone's weights go
        # to the head, so the face can't stretch between them when it nods.
        merge_group(meshes, "Neck", "Head")
    if has(dex, "rigid_body"):
        # The body (and a shell on it) is one solid piece: the chest bone's weights go to the
        # hips, so the body can't flex between them; neck, limbs and tail still bend.
        for o in meshes:
            src, dst = o.vertex_groups.get("Spine1"), o.vertex_groups.get("Waist") or o.vertex_groups.new(name="Waist")
            if src is None:
                continue
            for v in o.data.vertices:
                w = next((g.weight for g in v.groups if g.group == src.index), 0.0)
                if w > 0:
                    try:
                        w += dst.weight(v.index)
                    except RuntimeError:
                        pass
                    dst.add([v.index], w, "REPLACE")
            src.remove([v.index for v in o.data.vertices])
    bat = info.pop("bat", None)
    if bat:
        # Wings are fixed to the body at their base: nothing inside the body column (plus a
        # margin) follows a wing bone, so a downstroke can't sweep the membrane into the mouth.
        # With a jaw (Golbat) the lower half of the body column is the jaw, blended at the seam.
        for o in meshes:
            wing = [g for g in o.vertex_groups if g.name[1:].startswith(("Arm", "Forearm", "Hand", "FeelerW"))]
            ids = {g.index for g in wing}
            spine = o.vertex_groups.get("Spine1") or o.vertex_groups.new(name="Spine1")
            jawg = o.vertex_groups.get("LowerJaw") if has(dex, "jaw") else None
            for v in o.data.vertices:
                p_ = o.matrix_world @ v.co
                wing_w = sum(g.weight for g in v.groups if g.group in ids)
                low = p_.z < bat["mouth_z"] - 0.3 * bat["h"]
                leg = abs(p_.x - bat["cx"]) > bat["half"] * 1.15 and p_.z < bat["mouth_z"] - 0.12 * bat["h"] and wing_w < 0.5
                if jawg is not None and (low or leg):
                    # Below the mouth (lower lip, legs, feet) everything rides on the jaw, so the
                    # legs move with the body instead of stretching.
                    for g in list(o.vertex_groups):
                        g.remove([v.index])
                    jawg.add([v.index], 1.0, "REPLACE")
                    continue
                if abs(p_.x - bat["cx"]) > bat["half"] * 1.15:
                    # Beside the body: ears rising above the upper wing's root line (Crobat) are
                    # the head's. Within 2× the body's half-width, the wing's pull fades out from
                    # 4% to 10% of the height above that line.
                    line = bat["arm_lines"].get("L" if p_.x > bat["cx"] else "R")
                    if not line or abs(p_.x - bat["cx"]) > bat["half"] * 2.0:
                        continue
                    (x0, _, z0), (x1, _, z1) = line
                    t = (p_.x - x0) / (x1 - x0) if abs(x1 - x0) > 1e-9 else 0.0
                    above = (p_.z - (z0 + t * (z1 - z0))) / bat["h"]
                    keep = float(min(max((0.10 - above) / 0.06, 0.0), 1.0))  # 1: all wing, 0: none
                    if keep >= 1.0:
                        continue
                    moved = 0.0
                    for g in wing:
                        try:
                            w = g.weight(v.index)
                        except RuntimeError:
                            continue
                        moved += w * (1 - keep)
                        if keep > 0:
                            g.add([v.index], w * keep, "REPLACE")
                        else:
                            g.remove([v.index])
                    if moved > 0:
                        try:
                            moved += spine.weight(v.index)
                        except RuntimeError:
                            pass
                        spine.add([v.index], moved, "REPLACE")
                    continue
                for g in wing:
                    g.remove([v.index])
                if jawg is not None:
                    # A soft hinge: the jaw's pull fades in over a tall band (from just above the
                    # mouth's middle to well below it), eased, so the body rolls shut smoothly.
                    t = (bat["mouth_z"] + 0.05 * bat["h"] - p_.z) / (0.35 * bat["h"])
                    jw = float(min(max(t, 0.0), 1.0))
                    jw = jw * jw * (3 - 2 * jw)
                    for g in list(o.vertex_groups):
                        g.remove([v.index])
                    if jw > 0:
                        jawg.add([v.index], jw, "REPLACE")
                    if jw < 1:
                        spine.add([v.index], 1.0 - jw, "REPLACE")
                elif not any(g.group not in ids and g.weight > 0 for g in v.groups):
                    spine.add([v.index], 1.0, "REPLACE")
    for verts in pads.values():
        for oname, vi in verts:
            o = next(o for o in meshes if o.name == oname)
            for g in o.vertex_groups:
                g.remove([vi])
            (o.vertex_groups.get("Spine1") or o.vertex_groups.new(name="Spine1")).add([vi], 1.0, "REPLACE")
    rigid = info.pop("rigid", [])
    by_name = {o.name: o for o in meshes}
    for oname, idx, bone in rigid:  # segment pieces: one bone each, all of it
        o = by_name[oname]
        for g in o.vertex_groups:
            g.remove(idx)
        (o.vertex_groups.get(bone) or o.vertex_groups.new(name=bone)).add(idx, 1.0, "REPLACE")
    info["rigid_pieces"] = len(rigid)
    if has(dex, "feet_only"):
        lo_z, h = float(pts[:, 2].min()), float(np.ptp(pts[:, 2]))
        info["feet_confined"] = confine_legs_below(meshes, lo_z + 0.14 * h)
    if CFG["plan"][str(dex)] == "plesio":
        # The shell and body are solid: inside the shell's outline nothing follows a flipper.
        half_ = info["half"] * float(np.ptp(pts[:, 2]))
        cx_ = float((pts[:, 0].min() + pts[:, 0].max()) / 2)
        for o in meshes:
            fins = [g for g in o.vertex_groups if g.name[1:].startswith(("Arm", "Forearm", "Hand", "FeelerF"))]
            ids = {g.index for g in fins}
            waist = o.vertex_groups.get("Waist") or o.vertex_groups.new(name="Waist")
            for v in o.data.vertices:
                # Fully solid inside 85% of the shell's half-width, fully flipper beyond 120%,
                # an eased blend between, so the flipper bends smoothly out of the body.
                t = (abs((o.matrix_world @ v.co).x - cx_) / half_ - 0.85) / 0.35
                keep = min(max(t, 0.0), 1.0)
                keep = keep * keep * (3 - 2 * keep)
                if keep >= 1.0:
                    continue
                moved = 0.0
                for g in fins:
                    try:
                        w = g.weight(v.index)
                    except RuntimeError:
                        continue
                    moved += w * (1 - keep)
                    if keep > 0:
                        g.add([v.index], w * keep, "REPLACE")
                    else:
                        g.remove([v.index])
                if moved <= 0:
                    continue
                try:
                    moved += waist.weight(v.index)
                except RuntimeError:
                    pass
                waist.add([v.index], moved, "REPLACE")
    if tongue:
        info["tongue_verts"] = tongue_weights(meshes, tongue)
    # Separate pieces whose edges almost touch (Lapras' panels) get one set of weights too, so
    # no hairline gap can open between them.
    info["welded"] = weld_all(meshes, float(np.ptp(pts, 0).max()), 3e-3 if has(dex, "weld_close") else 1e-4)
    info["nearest_fixed"] = fixed
    info["verts"] = sum(len(o.data.vertices) for o in meshes)
    rig.show_in_front = True
    arm.display_type = "STICK"
    dst = f"{ROOT}/assets/rigged/{dex}.glb"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(
        filepath=dst, export_format="GLB", use_selection=True, export_yup=True,
        export_skins=True, export_animations=False, export_apply=False,
    )
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            with bpy.context.temp_override(area=area, region=area.regions[-1]):
                bpy.ops.view3d.view_axis(type="FRONT")
                bpy.ops.view3d.view_all()
    report[dex] = info
print(json.dumps(report))
