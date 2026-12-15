"""Pose and animate rigged 3D models that ship in an unusable rest pose.

The fan-made snake models (Ekans, Arbok, Dratini, Dragonair) are rigged but stand straight up on
their tail like a pole, with no animation. This writes a fixed copy of each: a coiled resting pose
baked into the bones (tail curled on the ground, body reared up in an S-curve) plus a looping
skeletal "idle" clip (a sway running down the body, a tail-tip flick, a head bob). Only bone
rotations change; meshes, textures and skins are untouched. The originals are never modified:
fixed copies live in backend/.cache/pokemon3d/posed/ and are served by the API.

All four rigs share a layout: a `Tail*` chain hanging down from the hips and a `Spine*` chain
pointing up, each bone extending along its local X axis. Local Y bends a bone forward/back and
local Z bends it sideways, so the same recipe fits every snake with per-snake proportions.

Most other models are rigged too (they come from the games) but ship without any animation, so
`bake_idle` gives them a generic loop from their bone names: breathing in the spine, a
head sway, a tail swish travelling down the chain, ear and feeler flicks, a slight arm swing.
"""

import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from pygltflib import (
    GLTF2,
    Accessor,
    Animation,
    AnimationChannel,
    AnimationChannelTarget,
    AnimationSampler,
    BufferView,
)

FPS = 30
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


@dataclass(frozen=True)
class Wave:
    """One rotation term: `base` degrees plus `amp` * sin(2π t / period − phase)."""

    axis: str | tuple[float, float, float]  # "x"/"y"/"z" or a unit vector, in the bone's frame
    base: float = 0.0
    amp: float = 0.0
    period: float = 3.2
    phase: float = 0.0

    def degrees(self, t: float) -> float:
        return self.base + self.amp * math.sin(2 * math.pi * t / self.period - self.phase)


@dataclass(frozen=True)
class SnakeRig:
    tail: tuple[str, ...]  # hips -> tip
    spine: tuple[str, ...]  # hips -> neck (the first bone sets the body's lean)
    head: str
    coil: float = 330.0  # total degrees the tail curls on the ground
    lean: float = -18.0  # first spine bone: tilt of the whole raised body
    curve: tuple[float, ...] = (-8, -6, 8, 12, 10, -8, -6)  # S-curve spread over the spine
    sway: float = 4.5  # side-to-side degrees per spine bone
    period: float = 3.2  # seconds per sway cycle (the clip loops three cycles)

    def bones(self) -> dict[str, list[Wave]]:
        out: dict[str, list[Wave]] = {self.tail[0]: [Wave("y", base=90)]}  # lay the tail flat
        rest = self.tail[1:]
        for i, bone in enumerate(rest):
            tip = i / max(1, len(rest) - 1)
            out[bone] = [
                Wave(
                    "z",
                    base=self.coil / len(rest),
                    amp=2 + 10 * tip**2,
                    period=self.period / 2,
                    phase=0.5 * i,
                )
            ]
        out[self.spine[0]] = [Wave("y", base=self.lean)]
        body = self.spine[1:]
        for i, bone in enumerate(body):
            bend = np.interp(i, np.linspace(0, len(body) - 1, len(self.curve)), self.curve)
            out[bone] = [
                Wave("y", base=float(bend), amp=3, period=self.period, phase=0.5 * i),
                Wave("z", amp=self.sway, period=self.period, phase=0.6 * i),
            ]
        out[self.head] = [
            Wave("y", base=-6, amp=5, period=self.period, phase=3.5),
            Wave("z", amp=6, period=self.period * 1.5, phase=1),
        ]
        return out


def _chain(prefix: str, n: int, start: int = 1) -> tuple[str, ...]:
    return tuple(f"{prefix}{i}" for i in range(start, start + n))


SNAKES: dict[int, SnakeRig] = {
    23: SnakeRig(tail=("Hips", *_chain("Tail", 13)), spine=_chain("Spine", 8), head="Head"),
    24: SnakeRig(
        tail=_chain("Tail", 11),
        spine=(*_chain("Spine", 9), "Neck"),
        head="Head",
        curve=(-6, -4, 6, 10, 8, -10, -12),
        coil=240.0,  # a looser coil: at 330° Arbok's tail tip ran back into its body
    ),
    147: SnakeRig(
        tail=("Hips", *_chain("Tail", 7)),
        spine=_chain("Spine", 4),
        head="Head",
        curve=(-10, 12, -6),
    ),
    148: SnakeRig(tail=("Hips", *_chain("Tail", 10)), spine=(*_chain("Spine", 7),), head="Head"),
}


def _qmul(a: list[float], b: list[float]) -> list[float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ]


@dataclass(frozen=True)
class Pulse:
    """A one-off move inside the loop: 0 outside [start, start + length], easing up to `amp`
    degrees and back (sin²), e.g. a knee folding while a foot takes a step."""

    axis: tuple[float, float, float]
    amp: float
    start: float
    length: float
    base: float = 0.0

    def degrees(self, t: float) -> float:
        u = (t - self.start) / self.length
        return self.amp * math.sin(math.pi * u) ** 2 if 0.0 <= u <= 1.0 else 0.0


def _rotate(rest: list[float], waves: list["Wave | Pulse"], t: float | None) -> list[float]:
    """Rest rotation followed by each wave (t=None: the base pose, no oscillation)."""
    q = list(rest)
    for w in waves:
        half = math.radians(w.base if t is None else w.degrees(t)) / 2
        x, y, z = AXES[w.axis] if isinstance(w.axis, str) else w.axis
        s = math.sin(half)
        q = _qmul(q, [x * s, y * s, z * s, math.cos(half)])
    return q


def pose_snake(src: Path, dst: Path, rig: SnakeRig) -> None:
    gltf = GLTF2().load(str(src))
    index = {n.name: i for i, n in enumerate(gltf.nodes)}
    bones = {}
    for name, waves in rig.bones().items():
        if name not in index:
            raise ValueError(f"{src.name}: no bone named {name}")
        bones[index[name]] = waves
    _write_idle(gltf, bones, rig.period * 3, dst)


def _read_floats(gltf: GLTF2, accessor_index: int) -> np.ndarray:
    """An accessor's float32 data as (count, components); keyframes are tightly packed floats."""
    acc = gltf.accessors[accessor_index]
    width = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc.type]
    if acc.bufferView is None:  # glTF: no buffer view means all zeros (sparse values unused here)
        return np.zeros((acc.count, width), dtype=np.float32)
    view = gltf.bufferViews[acc.bufferView]
    start = (view.byteOffset or 0) + (acc.byteOffset or 0)
    data = np.frombuffer(
        gltf.binary_blob(), dtype=np.float32, count=acc.count * width, offset=start
    )
    return data.reshape(acc.count, width)


def _rest_on_first_frame(gltf: GLTF2) -> None:
    """Make the first clip's opening frame the static pose, so an idle added on top starts from
    a pose that faces front (some rips' bind pose is turned sideways)."""
    clip = gltf.animations[0]
    for channel in clip.channels:
        sampler = clip.samplers[channel.sampler]
        if (
            channel.target.node is None
            or channel.target.path not in ("rotation", "translation", "scale")
            or sampler.interpolation == "CUBICSPLINE"
        ):
            continue
        value = _read_floats(gltf, sampler.output)[0].tolist()
        setattr(gltf.nodes[channel.target.node], channel.target.path, value)


def _write_idle(
    gltf: GLTF2, bones: dict[int, list["Wave | Pulse"]], duration: float, dst: Path
) -> None:
    """Bake `bones` (node index -> waves on top of its rest rotation) into a looping "idle" clip
    and save a copy. Each node's static rotation becomes the clip's base pose (t=None)."""
    blob = bytearray(gltf.binary_blob() or b"")
    times = np.arange(0, duration + 1e-6, 1 / FPS, dtype=np.float32)

    def accessor(data: np.ndarray, kind: str) -> int:
        while len(blob) % 4:
            blob.append(0)
        raw = data.astype(np.float32).tobytes()
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
        blob.extend(raw)
        acc = Accessor(
            bufferView=len(gltf.bufferViews) - 1,
            componentType=5126,  # float32
            count=len(times),
            type=kind,
            # Only time inputs carry bounds; empty lists would make the file invalid.
            min=[float(data.min())] if kind == "SCALAR" else None,
            max=[float(data.max())] if kind == "SCALAR" else None,
        )
        gltf.accessors.append(acc)
        return len(gltf.accessors) - 1

    clip = Animation(name="idle", channels=[], samplers=[])
    time_acc = accessor(times, "SCALAR")
    for node_index, waves in bones.items():
        node = gltf.nodes[node_index]
        rest = list(node.rotation or [0.0, 0.0, 0.0, 1.0])
        node.rotation = _rotate(rest, waves, None)  # posed even where the clip isn't playing
        frames = np.array([_rotate(rest, waves, float(t)) for t in times], dtype=np.float32)
        clip.samplers.append(
            AnimationSampler(input=time_acc, output=accessor(frames.reshape(-1), "VEC4"))
        )
        clip.channels.append(
            AnimationChannel(
                sampler=len(clip.samplers) - 1,
                target=AnimationChannelTarget(node=node_index, path="rotation"),
            )
        )
    gltf.animations = [*gltf.animations, clip]  # after any clip kept (bake_idle keep_as)
    gltf.buffers[0].byteLength = len(blob)
    gltf.set_binary_blob(bytes(blob))
    dst.parent.mkdir(parents=True, exist_ok=True)
    gltf.save_binary(str(dst))


# --- Generic idle for game-ripped rigs ---------------------------------------------------------

IDLE_SECONDS = 6.0  # every period below divides it, so the loop is seamless
# Bone roles by name, after dropping rip prefixes/suffixes ("004 Hips", "Head_9").
ROLES = (
    ("tail", re.compile(r"^[lr]?tail[a-z]?\d*$")),
    ("spine", re.compile(r"^(waist|spine\d*)$")),
    ("neck", re.compile(r"^neck\d*$")),
    ("head", re.compile(r"^head$")),
    ("flick", re.compile(r"^[lr]?(ear|feeler|hair)[a-z]?\d*$")),
    # Pokémon GO-style rigs name the upper arm and shin "L_UpperArm", "L_Calf" (Moltres). Wings
    # can have several forearm and hand segments (Articuno: LForeArm1, LForeArm2, LHand1…).
    ("arm", re.compile(r"^[lr](upper)?arm$")),
    ("forearm", re.compile(r"^[lr]forearm\d*$")),
    ("hand", re.compile(r"^[lr]hand\d*$")),
    ("thigh", re.compile(r"^[lr]thigh$")),
    ("leg", re.compile(r"^[lr](leg|calf)$")),
    ("foot", re.compile(r"^[lr]foot$")),
    # Only moved as a wing's root when the wing has no arm bone (Zapdos: LShoulder carries it).
    ("shoulder", re.compile(r"^[lr]shoulder$")),
)
# Limb styles by body plan (PokéAPI shape): the "arm" bones are arms, wings, fins or front legs.
# "worm": segmented bodies with no legs (Caterpie); "tentacles": every limb is a soft chain.
Style = str  # "arms" | "wings" | "fins" | "legs4" | "worm" | "tentacles" | "default"
TENTACLE = re.compile(r"^[lr](shoulder|arm|forearm|hand|feeler)[a-z]?\d*$")
SECOND_ENTITY = re.compile(r"^(hips|spine|head)b$")  # Kangaskhan's baby: HipsB, SpineB, HeadB
LEGS4_SECONDS = 12.0  # four-legged loops are longer: one step every 3 s, each foot once
# Walking order (left hind, left front, right hind, right front) and when each step starts.
STEP_ORDER = (("l", "hind", 1.0), ("l", "front", 4.0), ("r", "hind", 7.0), ("r", "front", 10.0))
STEP_SECONDS = 0.8
SIDE = np.array([1.0, 0.0, 0.0])  # models face +Z, so legs swing around the side (X) axis
UP = np.array([0.0, 1.0, 0.0])


def idle_seconds(style: Style) -> float:
    return LEGS4_SECONDS if style == "legs4" else IDLE_SECONDS


# 3ds Max "Biped" rigs (Exeggutor): "Bip001 L Thigh_03" -> lthigh, "Bip001 Spine1_011" -> spine1.
BIPED_PARTS = {"pelvis": "waist", "calf": "leg", "upperarm": "arm", "clavicle": "shoulder"}


def bone_role(name: str) -> str | None:
    base = re.sub(r"_\d+$", "", re.sub(r"^\d+\s+", "", name or "")).lower()
    biped = re.match(r"^bip\d+ (?:([lr]) )?([a-z]+\d*)$", base)
    if biped:
        side, part = biped.groups()
        base = (side or "") + BIPED_PARTS.get(part, part)
    # Pokémon GO-style rigs: "PG_Neck", "L_Thigh" -> neck, lthigh.
    base = re.sub(r"^([lr])_", r"\1", re.sub(r"^pg_", "", base))
    return next((role for role, pattern in ROLES if pattern.match(base)), None)


def _bend_axes(gltf: GLTF2, node_index: int) -> tuple[str, str]:
    """The two local axes a bone bends around: not the one it points along. Rigs disagree on
    which axis that is, so read it from where its children sit (or where it sits, for a tip)."""
    node = gltf.nodes[node_index]
    offsets = [gltf.nodes[c].translation for c in node.children or [] if gltf.nodes[c].translation]
    if not offsets and node.translation:
        offsets = [node.translation]
    reach = np.abs(np.array(offsets, dtype=float)).sum(axis=0) if offsets else np.array([1, 0, 0])
    along = "xyz"[int(np.argmax(reach))]
    first, second = (a for a in "xyz" if a != along)
    return first, second


def _base(name: str | None) -> str:
    return re.sub(r"_\d+$", "", re.sub(r"^\d+\s+", "", name or "")).lower()


def _chains(gltf: GLTF2, bones: list[int]) -> list[list[int]]:
    """Split bones into root-to-tip chains by parent/child links within the set, so an ear, a
    ribbon or a tentacle moves as one connected piece. At a branch (Sylveon's ribbons all hang
    off one FeelerF bone) the chain ends and each branch continues as its own full chain."""
    members = set(bones)
    parent = {c: i for i, n in enumerate(gltf.nodes) for c in n.children or []}
    out: list[list[int]] = []

    def walk(start: int) -> None:
        chain, cur = [start], start
        while True:
            nxt = [c for c in gltf.nodes[cur].children or [] if c in members]
            if len(nxt) != 1:
                out.append(chain)
                for c in nxt:
                    walk(c)
                return
            chain.append(nxt[0])
            cur = nxt[0]

    for root in sorted(b for b in members if parent.get(b) not in members):
        walk(root)
    return out


def _soft_chain(gltf: GLTF2, chain: list[int], k: int, loose: float = 1.0) -> dict[int, list]:
    """Appendage motion by build: one bone is stiff (a horn, hat or crest only rides the head),
    two sway a little, three or more whip: each segment lags its parent and swings wider
    toward the tip. `loose` scales it (ribbons and tentacles are looser than ears)."""
    n = len(chain)
    out: dict[int, list] = {}
    if n == 1:
        a, _ = _bend_axes(gltf, chain[0])
        return {chain[0]: [Wave(a, amp=1.5, period=3.0, phase=0.5 + 0.9 * k)]}
    reach = 9.0 if n == 2 else 14.0 if n < 5 else 18.0
    for i, j in enumerate(chain):
        a, b = _bend_axes(gltf, j)
        tip = i / (n - 1)
        amp = (3.0 + reach * tip) * loose / max(1.0, n / 4)  # long chains add up along the way
        out[j] = [
            Wave(a, amp=amp, period=3.0, phase=0.9 * k + 0.55 * i),
            Wave(b, amp=amp * 0.4, period=2.0, phase=0.9 * k + 0.4 * i),
        ]
    return out


def _ribbon(gltf: GLTF2, chain: list[int], k: int) -> dict[int, list]:
    """A long ribbon (Sylveon's) flows: a slow wave rolls from root to tip, each joint a step
    behind the last, with the swing building toward the tip so the end whips softly."""
    n = len(chain)
    out: dict[int, list] = {}
    for i, j in enumerate(chain):
        a, b = _bend_axes(gltf, j)
        tip = i / (n - 1)
        amp = 7.0 + 16.0 * tip  # loose all the way along, loosest at the end
        out[j] = [
            Wave(a, amp=amp, period=3.2, phase=0.9 * k + 1.1 * i),
            Wave(b, amp=amp * 0.7, period=2.4, phase=0.9 * k + 0.95 * i + 0.5),
        ]
    return out


TONGUE = re.compile(r"^tongue[a-z]\d+$")  # a long tongue chain we rig (Shellder: TongueA1..6)


def _flop(gltf: GLTF2, chain: list[int], k: int) -> dict[int, list]:
    """A long, soft tongue flops up and down: a wave rolls from root to tip about the side
    axis, each joint a beat behind and swinging wider toward the tip, with a small sway."""
    world = _world(gltf)
    n = max(len(chain) - 1, 1)
    out: dict[int, list] = {}
    for i, j in enumerate(chain):
        amp = 3.0 + 7.0 * (i / n)
        out[j] = [
            Wave(_local_axis(world, j, SIDE), amp=amp, period=2.6, phase=0.8 * k + 0.6 * i),
            Wave(_local_axis(world, j, UP), amp=amp * 0.25, period=3.9, phase=0.5 * i),
        ]
    return out


def _wavy_tongue(gltf: GLTF2, chain: list[int], k: int) -> dict[int, list]:
    """A long, loose tongue (Politoed's) waves like a noodle: every joint bends the same amount,
    a wave rolling root → tip with a bit over one wavelength along the tongue, so it always makes
    an S-curve; a slower side-to-side wave on top keeps it from moving in one plane."""
    world = _world(gltf)
    n = len(chain)
    step = 2.5 * math.pi / n  # a bit over one wavelength along the chain: always an S, never a bow
    out: dict[int, list] = {}
    for i, j in enumerate(chain):
        root = 0.5 if i == 0 else 1.0  # the root bends less, so the lips stay put
        out[j] = [
            Wave(
                _local_axis(world, j, SIDE), amp=22.0 * root, period=2.0, phase=0.8 * k + step * i
            ),
            Wave(
                _local_axis(world, j, UP), amp=15.0 * root, period=3.0, phase=0.5 + 0.7 * step * i
            ),
        ]
    return out


def _flow_chain(gltf: GLTF2, chain: list[int], k: int, sweep: float = 1.0) -> dict[int, list]:
    """Hair or fire (Rapidash's mane and tail): a wave rolls from root to tip, mostly side to
    side (about the up axis), each joint a beat behind the last and swinging wider toward the
    tip, with a little lift and fall."""
    world = _world(gltf)
    n = max(len(chain) - 1, 1)
    out: dict[int, list] = {}
    for i, j in enumerate(chain):
        amp = (3.0 + 7.0 * (i / n)) * sweep
        out[j] = [
            Wave(
                _local_axis(world, j, UP),
                amp=amp,
                period=3.4 if sweep == 1.0 else 4.0,
                phase=0.7 * k + 0.75 * i,
            ),
            Wave(_local_axis(world, j, SIDE), amp=amp * 0.3, period=2.6, phase=0.7 * k + 0.6 * i),
        ]
    return out


FAN_CURL = 7.0  # degrees each tail segment curls upward in the rest pose
FAN_SPREAD = 10.0  # degrees each side tail turns further outward at its root


def _fan_tails(gltf: GLTF2, chains: list[list[int]]) -> dict[int, list]:
    """Many tails from one root (Ninetales): in the rest pose each tail curls up segment by
    segment and the side tails spread outward, so they fan out instead of lying straight.
    They sway together, in step, with a lag along each tail, so neighbours never cross."""
    world = _world(gltf)
    centre_x = np.mean([world[c[0]][0, 3] for c in chains]) if chains else 0.0
    for chain in chains:
        root_x = world[chain[0]][0, 3] - centre_x
        if abs(root_x) > 1e-6:
            _rotate_world(gltf, chain[0], _axis_angle(UP, -np.sign(root_x) * FAN_SPREAD))
        tip_child = next(iter(gltf.nodes[chain[-1]].children or []), None)
        tip = tip_child if tip_child is not None else chain[-1]
        before = _world(gltf)[tip][1, 3]
        for sign in (1.0, -1.0):
            saved = [list(gltf.nodes[j].rotation or [0, 0, 0, 1]) for j in chain]
            for j in chain:
                _rotate_world(gltf, j, _axis_angle(SIDE, sign * FAN_CURL))
            if _world(gltf)[tip][1, 3] > before:  # curled up, not down
                break
            for j, rot in zip(chain, saved):
                gltf.nodes[j].rotation = rot
    world = _world(gltf)
    out: dict[int, list] = {}
    for chain in chains:
        n = max(len(chain) - 1, 1)
        for i, j in enumerate(chain):
            amp = 2.0 + 4.0 * (i / n)
            out[j] = [
                Wave(_local_axis(world, j, UP), amp=amp, period=3.6, phase=0.5 * i),
                Wave(_local_axis(world, j, SIDE), amp=amp * 0.4, period=2.8, phase=0.4 * i),
            ]
    return out


def _wing_flap(gltf: GLTF2, chain: list[int]) -> dict[int, list]:
    """A wing made of a bone chain flaps as one piece: its base swings slowly up and down
    (mirrored left and right), the next joint trails a beat behind, the rest stays rigid."""
    world = _world(gltf)
    tip_child = next(iter(gltf.nodes[chain[-1]].children or []), None)
    tip = world[tip_child if tip_child is not None else chain[-1]][:3, 3]
    side = 1.0 if tip[0] >= world[chain[0]][0, 3] else -1.0  # which way the wing reaches
    out: dict[int, list] = {
        chain[0]: [Wave(_local_axis(world, chain[0], FORWARD), amp=6.0 * side, period=3.0)]
    }
    if len(chain) > 1:
        out[chain[1]] = [
            Wave(_local_axis(world, chain[1], FORWARD), amp=2.5 * side, period=3.0, phase=0.6)
        ]
    return out


def _drape(gltf: GLTF2, chain: list[int], drop: float = 18.0, curl: float = 2.5) -> None:
    """Let a long, near-horizontal chain hang: tip its root down to `drop` degrees below
    horizontal and curl each following segment a little further, baked into the rest pose."""
    world = _world(gltf)
    tip_child = next(iter(gltf.nodes[chain[-1]].children or []), None)
    far = world[tip_child if tip_child is not None else chain[-1]][:3, 3]
    reach = far - world[chain[0]][:3, 3]
    if np.linalg.norm(reach) < 1e-9:
        return
    reach = reach / np.linalg.norm(reach)
    below = math.degrees(math.asin(max(-1.0, min(1.0, -reach[1]))))
    axis = np.cross(reach, DOWN)
    if below >= 20.0 or np.linalg.norm(axis) < 1e-6:
        return
    _rotate_world(gltf, chain[0], _axis_angle(axis, drop - below))
    for j in chain[1:]:
        _rotate_world(gltf, j, _axis_angle(axis, curl))


def _chain_position(name: str) -> int:
    digits = re.findall(r"\d+", re.sub(r"_\d+$", "", re.sub(r"^\d+\s+", "", name)))
    return int(digits[-1]) if digits else 0


def idle_waves(
    gltf: GLTF2,
    style: Style = "default",
    flowing: bool = False,
    stiff: frozenset[str] = frozenset(),
    wings: frozenset[str] = frozenset(),
    tail_style: str = "",
    flap: str = "",
    wing_roots: frozenset[str] = frozenset(),
    tongue_style: str = "",
) -> dict[int, list[Wave]]:
    """Gentle waves per bone, with limbs moving by `style`; empty when the rig has no
    recognisable bones."""
    joints = sorted({j for skin in gltf.skins for j in skin.joints})
    by_role: dict[str, list[int]] = {}
    parent = {c: i for i, n in enumerate(gltf.nodes) for c in n.children or []}
    limb = ("arm", "forearm", "hand")

    def role_of(j: int) -> str | None:
        # A numbered forearm or hand is a further segment of the same limb only when it hangs
        # off that limb (Articuno's LForeArm1 → LForeArm2). Off its own upper arm it's a second
        # arm (Machamp's LArm2 → LForeArm2 → LHand2, Kangaskhan's baby): left out, as before.
        role = bone_role(gltf.nodes[j].name)
        if role in limb[1:] and re.search(r"\d$", _base(gltf.nodes[j].name)):
            return role if j in parent and role_of(parent[j]) in limb else None
        return role

    for j in joints:
        role = role_of(j)
        if role:
            by_role.setdefault(role, []).append(j)
    heads = _multi_heads(gltf, joints)
    if not ({"spine", "head", "tail"} & by_role.keys()) and not heads:
        return {}
    out: dict[int, list[Wave]] = dict(heads)
    for k, j in enumerate(
        sorted(by_role.get("spine", []), key=lambda j: _chain_position(gltf.nodes[j].name))
    ):
        a, _ = _bend_axes(gltf, j)
        out[j] = [Wave(a, amp=2.5, period=3.0, phase=0.4 * k)]  # breathing rock
    for j in by_role.get("neck", []):
        a, _ = _bend_axes(gltf, j)
        out[j] = [Wave(a, amp=3.0, period=3.0, phase=0.8)]
    for j in by_role.get("head", []):
        a, b = _bend_axes(gltf, j)
        out[j] = [Wave(a, amp=4.0, period=6.0, phase=1.2), Wave(b, amp=3.0, period=3.0, phase=0.3)]
    tails = sorted(by_role.get("tail", []), key=lambda j: _chain_position(gltf.nodes[j].name))
    # Fish swim with their tail: a stronger, quicker swish. Everyone else: a slow, small sway.
    tail_amp, tail_tip, tail_period = (6.0, 10.0, 2.0) if style == "fins" else (4.0, 6.0, 3.0)
    for k, j in enumerate(tails):
        _, b = _bend_axes(gltf, j)
        tip = _chain_position(gltf.nodes[j].name) / max(
            1, max(_chain_position(gltf.nodes[t].name) for t in tails)
        )
        out[j] = [Wave(b, amp=tail_amp + tail_tip * tip, period=tail_period, phase=0.6 * k)]
    tongues = [j for j in joints if TONGUE.match(_base(gltf.nodes[j].name))]
    for k, chain in enumerate(_chains(gltf, tongues)):
        out.update(
            _wavy_tongue(gltf, chain, k) if tongue_style == "wavy" else _flop(gltf, chain, k)
        )
    if tail_style == "sweep":  # a big tail sweeping wide and slow side to side (Perrserker)
        for k, chain in enumerate(_chains(gltf, by_role.get("tail", []))):
            out.update(_flow_chain(gltf, chain, k, sweep=2.2))
    elif tail_style == "flow":  # long hair-like tails (Rapidash's mane, tail, ankle flames)
        for k, chain in enumerate(_chains(gltf, by_role.get("tail", []))):
            out.update(_flow_chain(gltf, chain, k))
    elif tail_style == "fan":  # many tails from one root (Ninetales)
        out.update(_fan_tails(gltf, _chains(gltf, by_role.get("tail", []))))
    # Wing-root bones flap with the wing below instead of flicking (Zapdos' upper wing spikes).
    flicks = [j for j in by_role.get("flick", []) if _base(gltf.nodes[j].name) not in wing_roots]
    if style == "tentacles":  # feelers join the tentacle chains below
        flicks = [j for j in flicks if not TENTACLE.match(_base(gltf.nodes[j].name))]
    for k, chain in enumerate(_chains(gltf, flicks)):
        loose = 1.6 if len(chain) >= 5 else 1.0  # long ribbons (Sylveon) hang loose and whippy
        if len(chain) >= 5:
            _drape(gltf, chain)  # a ribbon held out straight like a pole falls into a curve
        if _base(gltf.nodes[chain[0]].name) in wings:  # a wing built as a bone chain (Charizard)
            out.update(_wing_flap(gltf, chain))
            continue
        if _base(gltf.nodes[chain[0]].name) in stiff:  # a rigid object (Blastoise's cannons)
            out.update(_soft_chain(gltf, chain[:1], k))
            continue
        out.update(
            _ribbon(gltf, chain, k)
            if flowing and len(chain) >= 5
            else _soft_chain(gltf, chain, k, loose)
        )
    out.update(_second_entity(gltf, joints))
    out.update(_pendulum(gltf, joints))
    if style == "worm":
        out.update(_worm(gltf, by_role))
        return out
    if style == "tentacles":
        out.update(_tentacles(gltf, joints))
        return out
    # Limbs: (amplitude, period, phase) for upper limb, forearm and hand by style. Wings flap in a
    # ripple from shoulder to tip; fins scull; arms hang and swing slightly against the breath.
    if style == "crab":
        out.update(_crab_steps(gltf, joints))
    if style == "legs4":
        out.update(_leg_steps(gltf, by_role))
        return out
    if style == "arms":
        out.update(_weight_shift(gltf, by_role))
    limbs = {
        "wings": ((14.0, 1.5, 0.0), (9.0, 1.5, 0.5), (6.0, 1.5, 1.0)),
        "fins": ((8.0, 2.0, 0.0), (5.0, 2.0, 0.7), (4.0, 2.0, 1.4)),
        "arms": ((4.0, 3.0, math.pi), (3.0, 3.0, math.pi + 0.6), (2.0, 3.0, math.pi + 1.2)),
        "crab": (
            (9.0, 3.0, 0.0),
            (0.0, 3.0, 0.0),
            (3.0, 3.0, 1.2),
        ),  # whole arm lifts at the shoulder; claw sways
        "default": ((2.5, 3.0, math.pi), (2.0, 3.0, math.pi + 0.6), (0.0, 3.0, 0.0)),
    }[style]
    world = _world(gltf)
    side_of = lambda j: _base(gltf.nodes[j].name).replace("_", "")[:1]

    def lineage(j: int) -> set[int]:  # every bone above j
        up = set()
        while j in parent:
            j = parent[j]
            up.add(j)
        return up

    if style == "wings":
        # A wing with no arm bone hangs off its shoulder (Zapdos): the shoulder flaps it.
        armed = {side_of(j) for j in by_role.get("arm", [])}
        by_role["arm"] = by_role.get("arm", []) + [
            j for j in by_role.get("shoulder", []) if side_of(j) not in armed
        ]
        by_role["arm"] += [j for j in joints if _base(gltf.nodes[j].name) in wing_roots]
    for role, (amp, period, phase) in zip(("arm", "forearm", "hand"), limbs, strict=True):
        if amp == 0:
            continue
        for j in by_role.get(role, []):
            # Several segments of one chain in one role (Articuno's two forearm and two hand
            # bones) share that role's motion, so the wing bends along its length, no further.
            # Side by side (Zapdos' shoulder and wing spikes) each moves fully.
            amp_j = amp / sum(
                1 for o in by_role[role] if o == j or o in lineage(j) or j in lineage(o)
            )
            a, _ = _bend_axes(gltf, j)
            if style != "wings" or not flap:
                out[j] = [Wave(a, amp=amp_j, period=period, phase=phase)]
                continue
            # Birds flap: the wing rises and falls about the forward axis, mirrored left and
            # right so both wings go up together, the tip trailing the shoulder. "up" keeps a
            # smaller forward/back sweep on top; "up_only" (Aerodactyl) doesn't.
            side = 1.0 if _base(gltf.nodes[j].name).startswith("l") else -1.0
            if flap == "bat":
                # Bats flap like Zubat's own clip: a deep stroke (~40° at the shoulder, more
                # toward the tip) once a second, with the wing swinging forward a quarter-beat
                # behind, so each stroke curves down-and-forward, then up-and-back.
                k = {"arm": 0, "forearm": 1, "hand": 2}[role]
                deep = (40.0, 22.0, 16.0)[k]
                low = -18.0 if k == 0 else 0.0  # the stroke centres lower: wings dip below the body
                # Up-and-down about the forward axis, plus a forward/back sweep about the up axis
                # (a horizontal beat), a quarter-beat behind.
                out[j] = [
                    Wave(
                        _local_axis(world, j, FORWARD),
                        base=low * side,
                        amp=deep * side,
                        period=1.0,
                        phase=0.35 * k,
                    ),
                    Wave(
                        _local_axis(world, j, UP),
                        amp=(18.0, 10.0, 6.0)[k] * side,
                        period=1.0,
                        phase=0.35 * k + math.pi / 2,
                    ),
                ]
                continue
            waves = [
                Wave(_local_axis(world, j, FORWARD), amp=amp_j * side, period=period, phase=phase)
            ]
            if flap == "up":
                waves.append(Wave(a, amp=amp_j * 0.4, period=period, phase=phase + 0.8))
            out[j] = waves
    return out


def _local_axis(world: dict[int, np.ndarray], bone: int, axis: np.ndarray) -> tuple[float, ...]:
    """A world-space axis in a bone's own frame: turning the bone about it turns it about `axis`
    in the world (W·Δ = R·W when Δ's axis is Wᵀ·axis)."""
    w = world[bone][:3, :3]
    w = w / np.linalg.norm(w, axis=0)
    v = w.T @ axis
    return tuple(float(c) for c in v / np.linalg.norm(v))


def _worm(gltf: GLTF2, by_role: dict[str, list[int]]) -> dict[int, list[Wave]]:
    """A caterpillar ripple: the body chain (tail tip → spine → head) bends up and down in a
    wave running forward, with a little sideways sway, instead of a stiff rock."""
    key = lambda j: _chain_position(gltf.nodes[j].name)
    _lay_down(gltf, sorted(by_role.get("tail", []), key=key))
    world = _world(gltf)
    body = [
        *sorted(by_role.get("tail", []), key=key, reverse=True),
        *sorted(by_role.get("spine", []), key=key),
        *by_role.get("head", []),
    ]
    grounded = set(by_role.get("tail", []))  # laid along the floor: they barely lift
    out = {}
    for i, j in enumerate(body):
        _, side = _bend_axes(gltf, j)
        lift = 1.5 if j in grounded else 5.0
        out[j] = [
            Wave(_local_axis(world, j, SIDE), amp=lift, period=2.0, phase=-0.8 * i),
            Wave(side, amp=3.0, period=3.0, phase=0.5 * i),
        ]
    return out


LAY_DOWN = (
    82.0,
    4.0,
    0.0,
)  # degrees per tail segment from the hips back: all at the base, rest flat


def _lay_down(gltf: GLTF2, tail: list[int]) -> None:
    """Caterpillar rips stand straight up on their tail end (Caterpie, Weedle). The games show
    them with the front raised and the rest of the body along the ground: lay the tail
    segments down behind the hips, bending at the base so the rest lies flat (no curl), baked
    into the rest pose. The direction is checked (the tip must move backward), not assumed."""
    if not tail:
        return
    end = tail[-1]
    tip_child = next(iter(gltf.nodes[end].children or []), None)
    tip = tip_child if tip_child is not None else end
    before = _world(gltf)[tip][:3, 3]
    for sign in (1.0, -1.0):
        saved = [list(gltf.nodes[j].rotation or [0, 0, 0, 1]) for j in tail]
        for j, angle in zip(tail, (*LAY_DOWN, *[0.0] * len(tail))):
            _rotate_world(gltf, j, _axis_angle(SIDE, sign * angle))
        after = _world(gltf)[tip][:3, 3]
        if after[2] < before[2] and after[1] > before[1]:  # backward (-Z) and up off the floor
            return
        for j, rot in zip(tail, saved):
            gltf.nodes[j].rotation = rot


def _tentacles(gltf: GLTF2, joints: list[int]) -> dict[int, list]:
    """Squid-like limbs (Omanyte, Omastar): every arm/feeler chain droops if it sticks out
    sideways or up, then undulates as a loose chain, each out of step with the next."""
    bones = [j for j in joints if TENTACLE.match(_base(gltf.nodes[j].name))]
    out: dict[int, list] = {}
    for k, chain in enumerate(_chains(gltf, bones)):
        root = chain[0]
        end = chain[-1] if len(chain) > 1 else root
        world = _world(gltf)
        tip_child = next(iter(gltf.nodes[end].children or []), None)
        far = world[tip_child][:3, 3] if tip_child is not None else world[end][:3, 3]
        reach = far - world[root][:3, 3]
        if np.linalg.norm(reach) > 1e-9:
            reach = reach / np.linalg.norm(reach)
            below = math.degrees(math.asin(max(-1.0, min(1.0, -reach[1]))))
            axis = np.cross(reach, DOWN)
            if below < 15.0 and np.linalg.norm(axis) > 1e-6:  # sticking straight out: drape it
                _rotate_world(gltf, root, _axis_angle(axis, 30.0 - below))
        out.update(_soft_chain(gltf, chain, k, loose=1.3))
    return out


# Several heads on one body, each its own (spine or neck) chain: Dugtrio's SpineA1..HeadA, B, C;
# Dodrio's NeckA1..HeadA, B, C; Doduo's LNeck1..LHead and RNeck1..RHead.
MULTI_HEAD = re.compile(r"^(?:(spine|neck|head)([a-c])(\d*)|([lr])(spine|neck|head)(\d*))$")


NECK_SPREAD = 12.0  # degrees packed necks lean apart at their base


def _multi_heads(gltf: GLTF2, joints: list[int]) -> dict[int, list[Wave]]:
    """Several heads in one rig. Heads sit close together (side by side, in front of and
    behind each other), so nothing may move one toward another: every head leans only straight
    out from the group's centre and back, all in step (they spread and gather like a breath),
    and each turns in place a little at its own pace to look around."""
    groups: dict[str, list[tuple[str, int, int]]] = {}
    for j in joints:
        m = MULTI_HEAD.match(_base(gltf.nodes[j].name))
        if not m:
            continue
        kind, key, step = (
            (m.group(1), m.group(2), m.group(3))
            if m.group(1)
            else (m.group(5), m.group(4), m.group(6))
        )
        groups.setdefault(key, []).append((kind, int(step or 0), j))
    if len(groups) < 2 or not all(any(k == "head" for k, _, _ in g) for g in groups.values()):
        return {}  # one lettered chain is a second creature (Kangaskhan's baby), not this
    world = _world(gltf)
    heads = {key: next(j for k, _, j in g if k == "head") for key, g in groups.items()}
    centre = np.mean([world[j][:3, 3] for j in heads.values()], axis=0)
    # Heads on necks that the rip packs together (Doduo, Dodrio: they touch at rest) lean apart
    # from the neck base in the rest pose; a head at the centre stays where it is.
    for key, g in groups.items():
        necks = sorted((step, j) for k, step, j in g if k == "neck")
        offset = world[heads[key]][:3, 3] - centre
        offset[1] = 0.0
        if not necks or np.linalg.norm(offset) < 1e-6:
            continue
        root = necks[0][1]
        axis = np.cross(UP, offset / np.linalg.norm(offset))
        before = np.linalg.norm(offset)
        _rotate_world(gltf, root, _axis_angle(axis, NECK_SPREAD))
        moved = _world(gltf)[heads[key]][:3, 3] - centre
        moved[1] = 0.0
        if np.linalg.norm(moved) < before:  # went inward: turn the other way
            _rotate_world(gltf, root, _axis_angle(axis, -2 * NECK_SPREAD))
    world = _world(gltf)
    out = {}
    for k, key in enumerate(sorted(groups)):
        offset = world[heads[key]][:3, 3] - centre
        offset[1] = 0.0  # horizontal only
        out_dir = offset / np.linalg.norm(offset) if np.linalg.norm(offset) > 1e-9 else FORWARD
        lean = np.cross(UP, out_dir)  # turning about this tips the head along out_dir
        for kind, step, j in groups[key]:
            amp = 3.0 if kind == "head" else 1.0 + 0.4 * step
            waves = [Wave(_local_axis(world, j, lean), amp=amp, period=3.5, phase=0.3 * step)]
            if kind == "head":
                waves.append(
                    Wave(_local_axis(world, j, UP), amp=5.0, period=4.0 + 0.7 * k, phase=2.1 * k)
                )
            out[j] = waves
    return out


def _pendulum(gltf: GLTF2, joints: list[int]) -> dict[int, list[Wave]]:
    """A held pendulum (Hypno's, re-rigged into its hand: Pendulum1 at the grip, Pendulum2 at
    the weight) hangs straight down whatever the arm's pose, and swings slowly side to side."""
    names = {_base(gltf.nodes[j].name): j for j in joints}
    grip, weight = names.get("pendulum1"), names.get("pendulum2")
    if grip is None or weight is None:
        return {}
    arm_waves = _hypnotize(gltf, grip)
    world = _world(gltf)
    hang = world[weight][:3, 3] - world[grip][:3, 3]
    if np.linalg.norm(hang) < 1e-9:
        return {}
    hang = hang / np.linalg.norm(hang)
    axis = np.cross(hang, DOWN)
    if np.linalg.norm(axis) > 1e-6:
        angle = math.degrees(math.acos(float(np.clip(hang @ DOWN, -1.0, 1.0))))
        _rotate_world(gltf, grip, _axis_angle(axis / np.linalg.norm(axis), angle))
        world = _world(gltf)
    return {**arm_waves, grip: [Wave(_local_axis(world, grip, FORWARD), amp=12.0, period=2.4)]}


HYPNO_RAISE = 65.0  # degrees the pendulum arm comes forward from hanging: held out at chest height
HYPNO_FOREARM = 30.0  # the forearm bends up a little more


def _hypnotize(gltf: GLTF2, grip: int) -> dict[int, list[Wave]]:
    """The arm holding a pendulum is raised forward, as if about to hypnotise someone, and
    sways slowly side to side. The arm is found by walking up from the grip (hand, forearm,
    upper arm); the raise direction is checked (the hand must come forward)."""
    parent = {c: i for i, n in enumerate(gltf.nodes) for c in (n.children or [])}
    chain, j = [], parent.get(grip)
    while j is not None and len(chain) < 3:
        chain.append(j)
        j = parent.get(j)
    if len(chain) < 3:
        return {}
    hand, fore, upper = chain
    before = _world(gltf)[hand][:3, 3]
    for sign in (1.0, -1.0):
        saved = [list(gltf.nodes[k].rotation or [0, 0, 0, 1]) for k in (upper, fore)]
        _rotate_world(gltf, upper, _axis_angle(SIDE, sign * HYPNO_RAISE))
        _rotate_world(gltf, fore, _axis_angle(SIDE, sign * HYPNO_FOREARM))
        if _world(gltf)[hand][2, 3] > before[2]:  # forward is +Z
            break
        for k, rot in zip((upper, fore), saved):
            gltf.nodes[k].rotation = rot
    world = _world(gltf)
    return {upper: [Wave(_local_axis(world, upper, UP), amp=7.0, period=4.0, phase=0.3)]}


def _second_entity(gltf: GLTF2, joints: list[int]) -> dict[int, list[Wave]]:
    """A second creature in the same rig (Kangaskhan's baby: HipsB, SpineB, HeadB, Arm2…)
    gets its own quicker bob, out of step with the parent."""
    names = {_base(gltf.nodes[j].name): j for j in joints}
    if "headb" not in names:
        return {}
    out = {}
    for name, j in names.items():
        a, b = _bend_axes(gltf, j)
        if SECOND_ENTITY.match(name):
            amp = {"headb": 7.0, "spineb": 4.0, "hipsb": 2.0}[name]
            out[j] = [Wave(a, amp=amp, period=2.0, phase=math.pi), Wave(b, amp=amp / 2, period=3.0)]
        elif re.match(r"^[lr](arm|forearm|hand)2$", name):
            out[j] = [Wave(a, amp=6.0, period=2.0, phase=math.pi + 0.5)]
    return out


def _weight_shift(gltf: GLTF2, by_role: dict[str, list[int]]) -> dict[int, list[Wave]]:
    """Bipeds stand with feet planted and shift their weight: one knee softens, then the
    other (hip forward, knee back, ankle forward, so the foot stays flat)."""
    world = _world(gltf)
    out = {}
    for role, sign in (("thigh", -1.0), ("leg", 2.0), ("foot", -1.0)):
        for j in by_role.get(role, []):
            side = 0.0 if _base(gltf.nodes[j].name).startswith("l") else math.pi
            out[j] = [Wave(_local_axis(world, j, SIDE), amp=2.0 * sign, period=6.0, phase=side)]
    return out


# --- Idles for models without a skeleton: whole parts move -------------------------------------


@dataclass(frozen=True)
class NodeMotion:
    """How one mesh part of an unrigged model moves: `bob` floats it (fraction of the model's
    height), `breathe` swells it, `spin` turns it about its up axis (degrees)."""

    bob: float = 0.0
    breathe: float = 0.0
    spin: float = 0.0
    tilt: float = 0.0  # rocks it about its side axis (degrees): a wobble or shake
    period: float = 3.0
    phase: float = 0.0


def _model_height(gltf: GLTF2) -> float:
    lo, hi = [], []
    for mesh in gltf.meshes:
        for prim in mesh.primitives:
            acc = gltf.accessors[prim.attributes.POSITION]
            if acc.min and acc.max:
                lo.append(acc.min[1])
                hi.append(acc.max[1])
    return (max(hi) - min(lo)) if lo else 1.0


def bake_node_idle(src: Path, dst: Path, motions: dict[str, NodeMotion]) -> bool:
    """Write a copy of an unrigged model with a looping "idle" that moves whole mesh parts:
    keys are node indices ("3") or material names ("smoke"). Koffing and Weezing float and
    their gas puffs in and out; Gastly's gas aura swells around its body."""
    gltf = GLTF2().load(str(src))
    if gltf.skins or gltf.animations:
        return False
    height = _model_height(gltf)
    times = np.arange(0, IDLE_SECONDS + 1e-6, 1 / FPS, dtype=np.float32)
    tracks: list[tuple[int, str, np.ndarray]] = []
    for i, node in enumerate(gltf.nodes):
        mats = {
            gltf.materials[p.material].name
            for p in (gltf.meshes[node.mesh].primitives if node.mesh is not None else [])
            if p.material is not None
        }
        motion = (
            motions.get(str(i))
            or motions.get(node.name or "")
            or next((motions[m] for m in mats if m in motions), None)
        )
        motion = motion or motions.get("*")
        if motion is None:
            continue
        wave = np.sin(2 * math.pi * times / motion.period - motion.phase)
        if motion.bob:
            t0 = np.array(node.translation or [0.0, 0.0, 0.0], dtype=np.float32)
            tracks.append((i, "translation", t0 + np.outer(wave, [0, motion.bob * height, 0])))
        if motion.breathe:
            s0 = np.array(node.scale or [1.0, 1.0, 1.0], dtype=np.float32)
            tracks.append((i, "scale", np.outer(1 + motion.breathe * wave, s0)))
        if motion.spin or motion.tilt:
            rest = list(node.rotation or [0.0, 0.0, 0.0, 1.0])
            turns = (
                [Wave("y", amp=motion.spin, period=motion.period, phase=motion.phase)]
                if motion.spin
                else []
            )
            if motion.tilt:  # a wobble: rock side to side and a little front to back, out of step
                turns += [
                    Wave("z", amp=motion.tilt, period=motion.period, phase=motion.phase),
                    Wave(
                        "x",
                        amp=motion.tilt * 0.6,
                        period=motion.period * 1.3,
                        phase=motion.phase + 1.0,
                    ),
                ]
            frames = [_rotate(rest, turns, float(t)) for t in times]
            tracks.append((i, "rotation", np.array(frames, dtype=np.float32)))
    if not tracks:
        return False
    blob = bytearray(gltf.binary_blob() or b"")

    def accessor(data: np.ndarray, kind: str) -> int:
        while len(blob) % 4:
            blob.append(0)
        raw = data.astype(np.float32).tobytes()
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
        blob.extend(raw)
        gltf.accessors.append(
            Accessor(
                bufferView=len(gltf.bufferViews) - 1,
                componentType=5126,
                count=len(times),
                type=kind,
                min=[float(data.min())] if kind == "SCALAR" else None,
                max=[float(data.max())] if kind == "SCALAR" else None,
            )
        )
        return len(gltf.accessors) - 1

    clip = Animation(name="idle", channels=[], samplers=[])
    time_acc = accessor(times, "SCALAR")
    for node_index, path, frames in tracks:
        kind = "VEC4" if path == "rotation" else "VEC3"
        clip.samplers.append(
            AnimationSampler(input=time_acc, output=accessor(frames.reshape(-1), kind))
        )
        clip.channels.append(
            AnimationChannel(
                sampler=len(clip.samplers) - 1,
                target=AnimationChannelTarget(node=node_index, path=path),
            )
        )
    gltf.animations = [clip]
    gltf.buffers[0].byteLength = len(blob)
    gltf.set_binary_blob(bytes(blob))
    dst.parent.mkdir(parents=True, exist_ok=True)
    gltf.save_binary(str(dst))
    return True


def _leg_steps(gltf: GLTF2, by_role: dict[str, list[int]]) -> dict[int, list["Wave | Pulse"]]:
    """Four-legged idle legs, after the games' own idles: a gentle flex at the knee and ankle
    with each breath, and every few seconds one foot steps (hip forward, knee folds, ankle
    flexes, foot down) in walking order. Hanging legs swing around the side axis; sprawled
    legs (crabs, insects) lift around the axis that raises them."""
    world = _world(gltf)
    named = {}
    for role in ("arm", "forearm", "hand", "thigh", "leg", "foot"):
        for j in by_role.get(role, []):
            side = re.sub(r"^\d+\s+", "", gltf.nodes[j].name or "").lower()[0]
            named[(side, role)] = j
    chains = {"front": ("arm", "forearm", "hand"), "hind": ("thigh", "leg", "foot")}
    out: dict[int, list[Wave | Pulse]] = {}
    for side, kind, start in STEP_ORDER:
        upper, mid, low = (named.get((side, r)) for r in chains[kind])
        if upper is None or mid is None:
            continue
        reach = world[low if low is not None else mid][:3, 3] - world[upper][:3, 3]
        if np.linalg.norm(reach) < 1e-9:
            continue
        reach = reach / np.linalg.norm(reach)
        if -reach[1] > 0.6:  # hangs down: swing forward/back around the side axis
            axis, hip, knee, ankle = SIDE, -8.0, 20.0, 14.0
        else:  # sprawls out: lift it around the axis that raises it
            axis = np.cross(reach, UP)
            axis = axis / np.linalg.norm(axis) if np.linalg.norm(axis) > 1e-6 else SIDE
            hip, knee, ankle = 12.0, 10.0, 6.0
        phase = 0.5 if kind == "front" else 0.0
        for bone, step, breath in ((upper, hip, 0.0), (mid, knee, 2.0), (low, ankle, 3.0)):
            if bone is None:
                continue
            ax = _local_axis(world, bone, axis)
            out[bone] = [
                Pulse(ax, amp=step, start=start, length=STEP_SECONDS),
                *([Wave(ax, amp=breath, period=1.5, phase=phase)] if breath else []),
            ]
    return out


SHUFFLE = (("l", 1.2), ("r", 3.6))  # two-legged foot shuffle: which foot steps when (seconds)


def _shuffle(
    gltf: GLTF2, shuffle_lift: float = 1.0, whole_leg: bool = False
) -> dict[int, list[Pulse]]:
    """Two short legs shuffle their feet (Poliwag, Tangela): one foot lifts and sets down,
    then the other, as a small step in place (hip forward, knee bends, ankle tips)."""
    world = _world(gltf)
    named = {}
    for j in {j for skin in gltf.skins for j in skin.joints}:
        role = bone_role(gltf.nodes[j].name)
        if role in ("thigh", "leg", "foot"):
            named[(_base(gltf.nodes[j].name)[0], role)] = j
    out: dict[int, list[Pulse]] = {}
    for side, start in SHUFFLE:
        # whole_leg: only the hip turns, so knee and ankle ride along as one solid leg.
        steps = (
            (("thigh", -14.0),)
            if whole_leg
            else (("thigh", -10.0 * shuffle_lift), ("leg", 18.0), ("foot", 10.0))
        )
        for role, amp in steps:
            bone = named.get((side, role))
            if bone is not None:
                out[bone] = [
                    Pulse(_local_axis(world, bone, SIDE), amp=amp, start=start, length=0.7)
                ]
    return out


def _close_jaw(gltf: GLTF2, lower: str, upper: str) -> None:
    """A rip posed with its mouth hanging open (Farfetch'd's bill) closes it in the rest pose:
    the lower jaw turns about the side axis by whatever angle (within 35°) brings its tip
    closest to the upper jaw's tip. Tips are the jaws' end nodes (or the jaws themselves)."""
    names = {_base(n.name): i for i, n in enumerate(gltf.nodes) if n.name}
    jaw, top = names.get(lower), names.get(upper)
    if jaw is None or top is None:
        return
    tip = lambda j: next(iter(gltf.nodes[j].children or []), j)
    rest = list(gltf.nodes[jaw].rotation or [0, 0, 0, 1])
    best, best_gap = 0.0, None
    for deg in np.arange(-35.0, 35.5, 0.5):
        gltf.nodes[jaw].rotation = rest
        _rotate_world(gltf, jaw, _axis_angle(SIDE, float(deg)))
        world = _world(gltf)
        gap = float(np.linalg.norm(world[tip(jaw)][:3, 3] - world[tip(top)][:3, 3]))
        if best_gap is None or gap < best_gap:
            best, best_gap = float(deg), gap
    gltf.nodes[jaw].rotation = rest
    _rotate_world(gltf, jaw, _axis_angle(SIDE, best))


POUCH_ARMS = 60.0  # degrees the baby's arms come down onto the pouch's edge
POUCH_FOREARMS = 25.0
POUCH_TUCK = 75.0  # degrees the baby's legs fold back into its mother
POUCH_LEAN = 12.0  # degrees the baby leans back against the pouch


def _into_pouch(gltf: GLTF2, shift: np.ndarray) -> None:
    """Kangaskhan's baby stands on the ground in front of its mother in the rip. Move it into
    the pouch (its root bones, HipsB and SpineB, by `shift` in model space) and rest its arms
    down over the pouch's top edge, baked into the rest pose."""
    names = {_base(n.name): i for i, n in enumerate(gltf.nodes) if n.name}
    for root in ("hipsb", "spineb"):
        j = names.get(root)
        if j is not None:
            node = gltf.nodes[j]
            node.translation = list(np.array(node.translation or [0.0, 0.0, 0.0]) + shift)
    # Tuck the legs back into the mother (feet swing backward, out of view) and lean the
    # upper body back a little so it rests against the pouch's back wall.
    for side in "lr":
        thigh = names.get(f"{side}thigh2")
        if thigh is None:
            continue
        foot = names.get(f"{side}foot2", thigh)
        before = _world(gltf)[foot][2, 3]
        for direction in (1.0, -1.0):
            _rotate_world(gltf, thigh, _axis_angle(SIDE, direction * POUCH_TUCK))
            if _world(gltf)[foot][2, 3] < before:  # went backward (-Z)
                break
            _rotate_world(gltf, thigh, _axis_angle(SIDE, -direction * POUCH_TUCK))
    spine, head = names.get("spineb"), names.get("headb")
    if spine is not None and head is not None:
        before = _world(gltf)[head][2, 3]
        for direction in (1.0, -1.0):
            _rotate_world(gltf, spine, _axis_angle(SIDE, direction * POUCH_LEAN))
            if _world(gltf)[head][2, 3] < before:
                break
            _rotate_world(gltf, spine, _axis_angle(SIDE, -direction * POUCH_LEAN))
    world = _world(gltf)
    for side, sign in (("l", 1.0), ("r", -1.0)):
        arm, fore = names.get(f"{side}arm2"), names.get(f"{side}forearm2")
        if arm is None:
            continue
        before = world[fore if fore is not None else arm][1, 3]
        for direction in (1.0, -1.0):
            _rotate_world(gltf, arm, _axis_angle(FORWARD, direction * sign * POUCH_ARMS))
            if _world(gltf)[fore if fore is not None else arm][1, 3] < before:  # went down
                break
            _rotate_world(gltf, arm, _axis_angle(FORWARD, -direction * sign * POUCH_ARMS))
        if fore is not None:
            _rotate_world(gltf, fore, _axis_angle(SIDE, -POUCH_FOREARMS))


CRAB_STEP = 0.32  # seconds a crab leg takes to lift and set down


def _crab_steps(gltf: GLTF2, joints: list[int]) -> dict[int, list]:
    """Crab legs shuffle (Krabby, Kingler): every leg lifts and sets down on its own, one after
    another in a quick, even rhythm alternating sides, twice per loop. A leg is its front chain
    (L/RThigh, Leg, Foot) or a LegB<k>a..c chain; it lifts about the axis that raises it."""
    names = {_base(gltf.nodes[j].name): j for j in joints}
    legs = []
    for side in "lr":
        front = [names.get(f"{side}{b}") for b in ("thigh", "leg", "foot")]
        if all(j is not None for j in front):
            legs.append((side, 0, front))
        k = 1
        while f"{side}legb{k}a" in names:
            legs.append((side, k, [names.get(f"{side}legb{k}{c}") for c in "abc"]))
            k += 1
    legs.sort(key=lambda t: (t[1], t[0]))  # L0 R0 L1 R1 ...: alternate sides
    world = _world(gltf)
    out: dict[int, list] = {}
    n = len(legs)
    for i, (_, _, chain) in enumerate(legs):
        chain = [j for j in chain if j is not None]
        if len(chain) < 2:
            continue
        tip_child = next(iter(gltf.nodes[chain[-1]].children or []), None)
        reach = (
            world[tip_child if tip_child is not None else chain[-1]][:3, 3] - world[chain[0]][:3, 3]
        )
        axis = np.cross(reach, UP)
        axis = axis / np.linalg.norm(axis) if np.linalg.norm(axis) > 1e-6 else SIDE
        for rnd in range(2):
            start = rnd * IDLE_SECONDS / 2 + i * (IDLE_SECONDS / 2) / max(n, 1)
            for bone, amp in zip(chain, (30.0, -22.0, -12.0)):
                out.setdefault(bone, []).append(
                    Pulse(_local_axis(world, bone, axis), amp=amp, start=start, length=CRAB_STEP)
                )
    return out


# --- Relaxed arms ------------------------------------------------------------------------------

ARM_REST_BELOW = 55.0  # degrees below horizontal for a relaxed upper arm
TPOSE_BELOW = 35.0  # a rig with either upper arm nearer horizontal than this is T-posed
# Forced relaxing (our own rigs) leaves arms raised above this alone, and never swings an arm
# down by more than MAX_LOWER degrees: bigger swings drag the body along and warp the model.
FORCE_FROM_BELOW = -35.0
MAX_LOWER = 70.0
ELBOW_BEND = 25.0  # forearm bent forward, so the arm reads as shoulder + elbow
FORWARD = np.array([0.0, 0.0, 1.0])  # the models face +Z, toward the default camera
DOWN = np.array([0.0, -1.0, 0.0])


def _quat_matrix(q: list[float]) -> np.ndarray:
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def _matrix_quat(m: np.ndarray) -> list[float]:
    """Rotation matrix -> unit quaternion (x, y, z, w), choosing the numerically stable branch."""
    t = float(np.trace(m))
    if t > 0:
        s = 2 * math.sqrt(t + 1)
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, s / 4]
    else:
        i = int(np.argmax(np.diag(m)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2 * math.sqrt(1 + m[i, i] - m[j, j] - m[k, k])
        v = [0.0, 0.0, 0.0]
        v[i] = s / 4
        v[j] = (m[j, i] + m[i, j]) / s
        v[k] = (m[k, i] + m[i, k]) / s
        q = [*v, (m[k, j] - m[j, k]) / s]
    n = math.sqrt(sum(c * c for c in q))
    return [float(c / n) for c in q]


def _axis_angle(axis: np.ndarray, degrees: float) -> np.ndarray:
    x, y, z = axis / np.linalg.norm(axis)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.array(
        [
            [c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
            [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
            [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)],
        ]
    )


def _world(gltf: GLTF2) -> dict[int, np.ndarray]:
    """Node index -> 4x4 world matrix in the rest pose."""
    out: dict[int, np.ndarray] = {}

    def walk(i: int, parent: np.ndarray) -> None:
        n = gltf.nodes[i]
        local = np.eye(4)
        local[:3, :3] = _quat_matrix(n.rotation or [0, 0, 0, 1]) * np.array(n.scale or [1, 1, 1])
        local[:3, 3] = n.translation or [0, 0, 0]
        out[i] = parent @ local
        for c in n.children or []:
            walk(c, out[i])

    for root in gltf.scenes[gltf.scene or 0].nodes:
        walk(root, np.eye(4))
    return out


def _rotate_world(gltf: GLTF2, bone: int, rotation: np.ndarray) -> None:
    """Turn a bone by a world-space rotation, rewriting its local rotation: L' = P^-1 R P L."""
    parent = next((i for i, n in enumerate(gltf.nodes) if bone in (n.children or [])), None)
    p = _world(gltf)[parent][:3, :3] if parent is not None else np.eye(3)
    p = p / np.linalg.norm(p, axis=0)  # drop scale, keep rotation
    local = _quat_matrix(gltf.nodes[bone].rotation or [0, 0, 0, 1])
    gltf.nodes[bone].rotation = _matrix_quat(p.T @ rotation @ p @ local)


def _arm_drop(gltf: GLTF2, arm: int, fore: int) -> tuple[float, np.ndarray] | None:
    """How far an upper arm points below horizontal (degrees) and the world axis that lowers
    it; None for a degenerate arm."""
    world = _world(gltf)
    reach = world[fore][:3, 3] - world[arm][:3, 3]
    if np.linalg.norm(reach) < 1e-9:
        return None
    reach = reach / np.linalg.norm(reach)
    axis = np.cross(reach, DOWN)
    if np.linalg.norm(axis) < 1e-6:
        return None
    return math.degrees(math.asin(max(-1.0, min(1.0, -reach[1])))), axis


def relax_arms(gltf: GLTF2, rest_below: float = ARM_REST_BELOW, force: bool = False) -> int:
    """Lower T-posed upper arms to hang ARM_REST_BELOW degrees below horizontal and bend the
    elbows forward a little, baked into the rest pose. Decided per model, so both arms end up
    matching even when the rip holds them at slightly different angles (Charmeleon: 24° and
    28°). `force` relaxes arms that aren't T-posed too (rigs we built ourselves,).
    Returns how many arms changed."""
    by_name = {}
    for j in {j for skin in gltf.skins for j in skin.joints}:
        by_name[re.sub(r"_\d+$", "", re.sub(r"^\d+\s+", "", gltf.nodes[j].name or "")).lower()] = j
    arms = {}
    for side in "lr":
        arm, fore, hand = (by_name.get(f"{side}{b}") for b in ("arm", "forearm", "hand"))
        drop = _arm_drop(gltf, arm, fore) if arm is not None and fore is not None else None
        if drop is not None:
            arms[side] = (arm, fore, hand, *drop)
    if not arms or (not force and min(below for *_, below, _ in arms.values()) >= TPOSE_BELOW):
        return 0
    changed = 0
    for arm, fore, hand, below, axis in arms.values():
        if below >= rest_below - 2:
            continue
        if force and below < FORCE_FROM_BELOW:
            continue  # pointing up: not an arm held out, and swinging it down warps the body
        _rotate_world(gltf, arm, _axis_angle(axis, min(rest_below - below, MAX_LOWER)))
        changed += 1
        if hand is None:
            continue
        world = _world(gltf)
        forearm = world[hand][:3, 3] - world[fore][:3, 3]
        bend_axis = np.cross(forearm, FORWARD)
        if np.linalg.norm(forearm) > 1e-9 and np.linalg.norm(bend_axis) > 1e-6:
            _rotate_world(gltf, fore, _axis_angle(bend_axis, ELBOW_BEND))
    return changed


def bake_idle(
    src: Path,
    dst: Path,
    *,
    style: Style = "default",
    keep_as: str | None = None,
    keep_clips: bool = False,
    first_frame_rest: bool = False,
    arm_rest: float | None = None,
    relax: bool = True,
    flowing: bool = False,
    stiff: frozenset[str] = frozenset(),
    wings: frozenset[str] = frozenset(),
    wing_roots: frozenset[str] = frozenset(),
    tongue_style: str = "",
    gentle: bool = False,
    tail_style: str = "",
    calm: bool = False,
    shuffle: bool | str = False,
    flap: str = "",
    step_scale: float = 1.0,
    close_jaw: tuple[str, str] | None = None,
    pouch: tuple[float, float, float] | None = None,
    jaw: float = 0.0,
    lid: float = 0.0,
    limb_scale: float = 1.0,
) -> bool:
    """Write a copy of a rigged model with a generic looping "idle" clip, limbs moving by
    `style` ("arms" also lowers T-posed arms into a relaxed rest pose). Models that already
    animate are skipped unless `keep_as` renames their clips (an Eeveelution's flip becomes
    "Trick") so the idle can be the default. Returns False (writes nothing) for unrigged models
    and ones with no recognisable bones; those keep the viewer's procedural motion."""
    gltf = GLTF2().load(str(src))
    if not gltf.skins or (gltf.animations and keep_as is None and not keep_clips):
        return False
    for i, clip in enumerate(gltf.animations if keep_as else []):
        clip.name = keep_as if i == 0 else f"{keep_as} {i + 1}"
    if first_frame_rest and gltf.animations:
        _rest_on_first_frame(gltf)  # this rip's bind pose is turned; the clip's first frame isn't
    if close_jaw:
        _close_jaw(gltf, *close_jaw)
    if pouch:
        _into_pouch(gltf, np.array(pouch))
    if not relax:
        pass  # arms already posed as the Pokémon holds them (Magmortar's forward cannons)
    elif arm_rest is not None:
        relax_arms(gltf, arm_rest, force=True)  # our own rigs: always settle the arms
    elif style == "arms":
        relax_arms(gltf)
    bones = idle_waves(
        gltf, style, flowing, stiff, wings, tail_style, flap, wing_roots, tongue_style
    )
    if calm:  # less whole-body bob from the breath (spine rock, knee flex); foot steps stay
        body = {"spine", "neck", "thigh", "leg", "foot", "arm", "forearm", "hand"}
        bones = {
            j: [
                replace(w, amp=w.amp * 0.35)
                if isinstance(w, Wave) and bone_role(gltf.nodes[j].name) in body
                else w
                for w in ws
            ]
            for j, ws in bones.items()
        }
    if jaw:  # a mouth that opens and closes slowly (Golbat: the LowerJaw bone we rig)
        world = _world(gltf)
        for j, node in enumerate(gltf.nodes):
            if _base(node.name) == "lowerjaw":
                # Opens (one way only, never past closed: base = half the swing) every 2 s.
                bones.setdefault(j, []).append(
                    Wave(
                        _local_axis(world, j, SIDE),
                        base=jaw / 2,
                        amp=jaw / 2,
                        period=2.0,
                        phase=0.4,
                    )
                )
    if lid:  # a hinged shell (Shellder's Lid bone): opens and shuts, up and down only
        world = _world(gltf)
        for j, node in enumerate(gltf.nodes):
            if _base(node.name) == "lid":
                bones[j] = [
                    Wave(_local_axis(world, j, SIDE), base=lid / 2, amp=lid / 2, period=3.0)
                ]
    if limb_scale != 1.0:  # bigger arm and leg motion (each limb visibly moving on its own)
        limbs = {"arm", "forearm", "hand", "thigh", "leg", "foot"}
        bones = {
            j: [
                replace(w, amp=w.amp * limb_scale)
                if isinstance(w, Wave) and bone_role(gltf.nodes[j].name) in limbs
                else w
                for w in ws
            ]
            for j, ws in bones.items()
        }
    if step_scale != 1.0:  # bigger steps: the knee lifts higher (Ponyta)
        bones = {
            j: [replace(w, amp=w.amp * step_scale) if isinstance(w, Pulse) else w for w in ws]
            for j, ws in bones.items()
        }
    if shuffle:  # short legs shuffle their feet
        if shuffle == "whole":  # nothing bends below the hip: knees and ankles stay still
            for j in list(bones):
                if bone_role(gltf.nodes[j].name) in ("leg", "foot"):
                    del bones[j]
        for j, pulses in _shuffle(gltf, whole_leg=shuffle == "whole").items():
            bones.setdefault(j, []).extend(pulses)
    if gentle:  # round, swollen bodies pinch under skinning: half the motion everywhere
        bones = {
            j: [replace(w, amp=w.amp * 0.5) if hasattr(w, "amp") else w for w in ws]
            for j, ws in bones.items()
        }
    if not bones:
        return False
    _write_idle(gltf, bones, idle_seconds(style), dst)
    return True


def swap_textures(model: Path, textures_from: Path, dst: Path) -> int:
    """Copy `model` with each embedded image replaced by the same-named image from
    `textures_from` (names compared without extension): a shiny version of a posed model whose
    own shiny file is a separate, unposed rip. Returns how many images were swapped."""
    target, source = GLTF2().load(str(model)), GLTF2().load(str(textures_from))
    src_blob = source.binary_blob() or b""
    blob = bytearray(target.binary_blob() or b"")
    by_name = {Path(i.name or "").stem: i for i in source.images if i.bufferView is not None}
    # Re-exported models (Blender names unnamed images "Image_0") fall back to image order.
    by_order = len(source.images) == len(target.images)
    swapped = 0
    for i, image in enumerate(target.images):
        match = by_name.get(Path(image.name or "").stem)
        if match is None and by_order and source.images[i].bufferView is not None:
            match = source.images[i]
        if match is None:
            continue
        view = source.bufferViews[match.bufferView]
        data = src_blob[view.byteOffset or 0 : (view.byteOffset or 0) + view.byteLength]
        while len(blob) % 4:
            blob.append(0)
        target.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=len(data)))
        blob.extend(data)
        image.bufferView = len(target.bufferViews) - 1
        image.mimeType = match.mimeType or image.mimeType
        swapped += 1
    target.buffers[0].byteLength = len(blob)
    target.set_binary_blob(bytes(blob))
    target.save_binary(str(dst))
    return swapped


# The games colour fire with a shader; the rips keep only its greyscale masks (a flame shape and
# a noise stencil), which render grey. Coloured like the rips that ship coloured flames
# (Charmander, Charmeleon): black -> red, white -> yellow, with a soft glow.
FLAME_DARK = np.array([232.0, 64.0, 32.0])
FLAME_LIGHT = np.array([250.0, 205.0, 50.0])
FLAME_GLOW = [0.6, 0.35, 0.1]


def _mat_base(name: str | None) -> str:
    """A material's name without Blender's ".001"-style suffix (re-exported models get one)."""
    return re.sub(r"\.\d{3}$", "", name or "")


def tint_flames(src: Path, dst: Path, materials: set[str]) -> int:
    """Copy a model with the named greyscale fire materials coloured and glowing. Returns how
    many materials changed (0 writes nothing)."""
    import io

    from PIL import Image

    gltf = GLTF2().load(str(src))
    blob = bytearray(gltf.binary_blob() or b"")
    done: dict[int, int] = {}  # image index -> new bufferView, for images shared by materials
    changed = 0
    for material in gltf.materials:
        pbr = material.pbrMetallicRoughness
        if _mat_base(material.name) not in materials or pbr is None or pbr.baseColorTexture is None:
            continue
        texture = gltf.textures[pbr.baseColorTexture.index]
        source = texture.source
        if source is None:
            source = (texture.extensions or {}).get("EXT_texture_webp", {}).get("source")
        image = gltf.images[source] if source is not None else None
        if image is None or image.bufferView is None:
            continue
        if source not in done:
            view = gltf.bufferViews[image.bufferView]
            start = view.byteOffset or 0
            grey = Image.open(io.BytesIO(bytes(blob[start : start + view.byteLength]))).convert("L")
            t = (np.asarray(grey, dtype=np.float64) / 255.0)[..., None]
            rgb = (FLAME_DARK * (1 - t) + FLAME_LIGHT * t).round().astype(np.uint8)
            out = io.BytesIO()
            fmt = "WEBP" if image.mimeType == "image/webp" else "PNG"
            Image.fromarray(rgb, "RGB").save(out, fmt, lossless=True)
            while len(blob) % 4:
                blob.append(0)
            gltf.bufferViews.append(
                BufferView(buffer=0, byteOffset=len(blob), byteLength=out.tell())
            )
            blob.extend(out.getvalue())
            done[source] = len(gltf.bufferViews) - 1
        image.bufferView = done[source]
        material.emissiveTexture = pbr.baseColorTexture
        material.emissiveFactor = FLAME_GLOW
        changed += 1
    if not changed:
        return 0
    gltf.buffers[0].byteLength = len(blob)
    gltf.set_binary_blob(bytes(blob))
    gltf.save_binary(str(dst))
    return changed


SOLID_BELOW = 0.1  # a "transparent" material with less than this share of see-through texels


def fix_alpha(path: Path) -> int:
    """Rips sometimes mark solid materials as blended (Farfetch'd's body, Moltres' body and
    eyes). Blended surfaces don't hide what's behind them, so the face overlays flicker and the
    body shows through. Such a material, mostly solid, renders opaque instead. Real overlays (eyes, beak decals) stay blended. Rewrites the
    file in place; returns how many materials changed."""
    import io

    from PIL import Image

    gltf = GLTF2().load(str(path))
    blob = gltf.binary_blob() or b""
    changed = 0
    for material in gltf.materials:
        pbr = material.pbrMetallicRoughness
        if material.alphaMode != "BLEND" or pbr is None or pbr.baseColorTexture is None:
            continue
        texture = gltf.textures[pbr.baseColorTexture.index]
        source = texture.source
        if source is None:
            source = (texture.extensions or {}).get("EXT_texture_webp", {}).get("source")
        image = gltf.images[source] if source is not None else None
        if image is None or image.bufferView is None:
            continue
        view = gltf.bufferViews[image.bufferView]
        start = view.byteOffset or 0
        alpha = np.asarray(
            Image.open(io.BytesIO(blob[start : start + view.byteLength])).convert("RGBA")
        )[..., 3]
        if (alpha < 250).mean() < SOLID_BELOW:
            # Opaque, not a cut-out: the few see-through texels are a shading mask the games
            # keep in alpha (Farfetch'd's beak line), and cutting them out leaves a hole.
            material.alphaMode, material.alphaCutoff = "OPAQUE", None
            changed += 1
    if changed:
        gltf.save_binary(str(path))
    return changed


def fill_alpha_band(
    path: Path, materials: set[str], colour: tuple[int, int, int] | None = None
) -> int:
    """A texture region the game marks fully see-through and colours with a shader (Farfetch'd's
    band around the eyes) shows its raw, darker texels once the material is opaque, and reads as
    a sunken hole. Paint those texels with the colour of the texels just around them, so the face
    is one smooth surface. Rewrites the file in place; returns how many images changed."""
    import io

    from PIL import Image

    gltf = GLTF2().load(str(path))
    blob = bytearray(gltf.binary_blob() or b"")
    changed = 0
    for material in gltf.materials:
        pbr = material.pbrMetallicRoughness
        if _mat_base(material.name) not in materials or pbr is None or pbr.baseColorTexture is None:
            continue
        texture = gltf.textures[pbr.baseColorTexture.index]
        source = texture.source
        if source is None:
            source = (texture.extensions or {}).get("EXT_texture_webp", {}).get("source")
        image = gltf.images[source] if source is not None else None
        if image is None or image.bufferView is None:
            continue
        view = gltf.bufferViews[image.bufferView]
        start = view.byteOffset or 0
        img = Image.open(io.BytesIO(bytes(blob[start : start + view.byteLength]))).convert("RGBA")
        a = np.asarray(img).copy()
        hole = a[..., 3] < 250
        if not hole.any():
            continue
        # Fill from the edges inward: each pass, every unfilled texel next to filled ones takes
        # their average, so the colours around the band flow smoothly into it (no flat patch).
        rgb = a[..., :3].astype(np.float64)
        known = ~hole
        while not known.all():
            acc = np.zeros_like(rgb)
            cnt = np.zeros(known.shape)
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
                k = np.roll(np.roll(known, dy, 0), dx, 1)
                acc += np.roll(np.roll(rgb, dy, 0), dx, 1) * k[..., None]
                cnt += k
            grow = ~known & (cnt > 0)
            if not grow.any():
                break
            rgb[grow] = acc[grow] / cnt[grow][..., None]
            known |= grow
        if colour is not None:  # the colour the game's shader paints there (Farfetch'd's mask)
            rgb[hole] = np.array(colour, dtype=np.float64)
        # Smooth inside the filled band (several box-blur passes), so it reads as even colour
        # instead of the grain of the texels it was filled from; the rest is untouched.
        soft = rgb.copy()
        for _ in range(6):
            soft = (
                sum(np.roll(np.roll(soft, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
                / 9.0
            )
            soft[~hole] = rgb[~hole]
        rgb[hole] = soft[hole]
        a[..., :3] = rgb.round().astype(np.uint8)
        a[..., 3] = 255
        out = io.BytesIO()
        Image.fromarray(a, "RGBA").save(
            out, "WEBP" if image.mimeType == "image/webp" else "PNG", lossless=True
        )
        while len(blob) % 4:
            blob.append(0)
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=out.tell()))
        blob.extend(out.getvalue())
        image.bufferView = len(gltf.bufferViews) - 1
        changed += 1
    if changed:
        gltf.buffers[0].byteLength = len(blob)
        gltf.set_binary_blob(bytes(blob))
        gltf.save_binary(str(path))
    return changed


PAD_TEXELS = 12  # how far texture islands are extended into the background


def pad_texture(path: Path, materials: set[str]) -> int:
    """Texture padding. Some rips cut their texture islands tightly on a black background
    (Lapras), so wherever two islands meet on the model the renderer blends in a sliver of
    black: a thin dark line along every seam. Extend each island's colours PAD_TEXELS texels
    outward into the background. The background is the near-black area connected to the
    image's border, so black features inside islands (pupils, markings) are left alone.
    Rewrites the file in place; returns how many images changed."""
    import io

    from PIL import Image

    gltf = GLTF2().load(str(path))
    blob = bytearray(gltf.binary_blob() or b"")
    done: dict[int, int] = {}
    for material in gltf.materials:
        pbr = material.pbrMetallicRoughness
        if _mat_base(material.name) not in materials or pbr is None or pbr.baseColorTexture is None:
            continue
        texture = gltf.textures[pbr.baseColorTexture.index]
        source = texture.source
        if source is None:
            source = (texture.extensions or {}).get("EXT_texture_webp", {}).get("source")
        image = gltf.images[source] if source is not None else None
        if image is None or image.bufferView is None or source in done:
            continue
        view = gltf.bufferViews[image.bufferView]
        start = view.byteOffset or 0
        img = Image.open(io.BytesIO(bytes(blob[start : start + view.byteLength]))).convert("RGBA")
        a = np.asarray(img).copy()
        dark = a[..., :3].astype(int).sum(2) < 160  # black, and the dark blurred rim of each island
        # Background: dark texels connected to the border (flood fill by repeated growth).
        bg = np.zeros_like(dark)
        bg[0, :], bg[-1, :], bg[:, 0], bg[:, -1] = dark[0, :], dark[-1, :], dark[:, 0], dark[:, -1]
        while True:
            grown = bg.copy()
            grown[1:] |= bg[:-1]
            grown[:-1] |= bg[1:]
            grown[:, 1:] |= bg[:, :-1]
            grown[:, :-1] |= bg[:, 1:]
            grown &= dark
            if (grown == bg).all():
                break
            bg = grown
        # Also drop the island's outermost texel (its edge is blended toward black).
        edge = bg.copy()
        edge[1:] |= bg[:-1]
        edge[:-1] |= bg[1:]
        edge[:, 1:] |= bg[:, :-1]
        edge[:, :-1] |= bg[:, 1:]
        bg = edge
        rgb = a[..., :3].astype(np.float64)
        known = ~bg
        for _ in range(PAD_TEXELS):
            acc = np.zeros_like(rgb)
            cnt = np.zeros(known.shape)
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                k = np.roll(np.roll(known, dy, 0), dx, 1)
                acc += np.roll(np.roll(rgb, dy, 0), dx, 1) * k[..., None]
                cnt += k
            grow = ~known & (cnt > 0)
            if not grow.any():
                break
            rgb[grow] = acc[grow] / cnt[grow][..., None]
            known |= grow
        a[..., :3] = rgb.round().astype(np.uint8)
        out = io.BytesIO()
        Image.fromarray(a, "RGBA").save(
            out, "WEBP" if image.mimeType == "image/webp" else "PNG", lossless=True
        )
        while len(blob) % 4:
            blob.append(0)
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=out.tell()))
        blob.extend(out.getvalue())
        image.bufferView = len(gltf.bufferViews) - 1
        done[source] = image.bufferView
    if done:
        gltf.buffers[0].byteLength = len(blob)
        gltf.set_binary_blob(bytes(blob))
        gltf.save_binary(str(path))
    return len(done)


def recolor_texture(
    path: Path,
    material: str,
    source: "tuple[int, int, int] | str",
    target: tuple[int, int, int],
    tolerance: float = 45.0,
) -> int:
    """Paint every texel of `material`'s texture within `tolerance` of colour `source` with
    colour `target`, keeping each texel's shading (its brightness relative to `source`).
    Farfetch'd: its mouth lining (purple) ends up beside the eyes once the bill is closed and
    reads as a hole; painted head colour, the face is solid. Returns texels changed."""
    import io

    from PIL import Image

    gltf = GLTF2().load(str(path))
    blob = bytearray(gltf.binary_blob() or b"")
    changed = 0
    for mat in gltf.materials:
        pbr = mat.pbrMetallicRoughness
        if _mat_base(mat.name) != material or pbr is None or pbr.baseColorTexture is None:
            continue
        texture = gltf.textures[pbr.baseColorTexture.index]
        src = texture.source
        if src is None:
            src = (texture.extensions or {}).get("EXT_texture_webp", {}).get("source")
        image = gltf.images[src] if src is not None else None
        if image is None or image.bufferView is None:
            continue
        view = gltf.bufferViews[image.bufferView]
        start = view.byteOffset or 0
        a = np.asarray(
            Image.open(io.BytesIO(bytes(blob[start : start + view.byteLength]))).convert("RGBA")
        ).copy()
        rgb = a[..., :3].astype(np.float64)
        if source == "reddish":  # a whole reddish-purple family, dark to light (a mouth lining)
            hit = (rgb[..., 0] > rgb[..., 1] + 35) & (rgb[..., 2] > rgb[..., 1] + 5)
            ref = rgb[hit].sum(1).mean() if hit.any() else 1.0
        else:
            hit = np.linalg.norm(rgb - np.array(source, dtype=np.float64), axis=2) < tolerance
            ref = max(sum(source), 1)
        if not hit.any():
            continue
        shade = rgb[hit].sum(1, keepdims=True) / ref
        a[hit, :3] = (
            np.clip(np.array(target, dtype=np.float64) * shade, 0, 255).round().astype(np.uint8)
        )
        changed += int(hit.sum())
        out = io.BytesIO()
        Image.fromarray(a, "RGBA").save(
            out, "WEBP" if image.mimeType == "image/webp" else "PNG", lossless=True
        )
        while len(blob) % 4:
            blob.append(0)
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=out.tell()))
        blob.extend(out.getvalue())
        image.bufferView = len(gltf.bufferViews) - 1
    if changed:
        gltf.buffers[0].byteLength = len(blob)
        gltf.set_binary_blob(bytes(blob))
        gltf.save_binary(str(path))
    return changed
