"""Checks on the committed re-rigged models (assets/rigged/*.glb), so a broken or stale rig is
caught before it ships: every vertex weighted, every joint and clip channel pointing at a real
node, the chains we built present and driving vertices, and a bat's face free of wing weight
(Crobat's head was pulled around by its wings: its rig predated that rule)."""

import sys
from pathlib import Path

import numpy as np
import pytest
from pygltflib import GLTF2

from app.ingest.models3d import NODE_IDLES, RIGGED_DIR

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "blender"))
import traits

RIGGED = sorted(RIGGED_DIR.glob("*.glb"), key=lambda p: int(p.stem)) if RIGGED_DIR.exists() else []
COMPONENTS = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _read(gltf: GLTF2, index: int) -> np.ndarray:
    acc = gltf.accessors[index]
    view = gltf.bufferViews[acc.bufferView]
    dtype, width = COMPONENTS[acc.componentType], WIDTH[acc.type]
    stride = view.byteStride or np.dtype(dtype).itemsize * width
    raw = np.frombuffer(
        gltf.binary_blob(), dtype=np.uint8, count=view.byteLength, offset=view.byteOffset or 0
    )
    start = acc.byteOffset or 0
    rows = np.lib.stride_tricks.as_strided(
        raw[start:], shape=(acc.count, stride), strides=(stride, 1)
    )
    out = (
        np.ascontiguousarray(rows[:, : np.dtype(dtype).itemsize * width])
        .view(dtype)
        .reshape(acc.count, width)
    )
    if acc.normalized and dtype != np.float32:
        out = out.astype(np.float32) / np.iinfo(dtype).max
    return out.astype(np.float32) if dtype == np.float32 or acc.normalized else out


def _skinned(gltf: GLTF2):
    """(positions, joint node indices per vertex, weights) for every skinned primitive."""
    for node in gltf.nodes:
        if node.mesh is None or node.skin is None:
            continue
        joints = gltf.skins[node.skin].joints
        for prim in gltf.meshes[node.mesh].primitives:
            a = prim.attributes
            if a.JOINTS_0 is None:
                continue
            idx = _read(gltf, a.JOINTS_0).astype(int)
            yield _read(gltf, a.POSITION), np.array(joints)[idx], _read(gltf, a.WEIGHTS_0), joints


def _weights_by_bone(gltf: GLTF2, at_least: float = 0.05) -> dict[str, float]:
    """How many vertices each bone moves (by at least `at_least` of their weight)."""
    total: dict[str, float] = {}
    for _, jn, w, _ in _skinned(gltf):
        for j, wt in zip(jn.ravel(), w.ravel()):
            if wt > at_least:
                name = gltf.nodes[j].name
                total[name] = total.get(name, 0) + 1
    return total


@pytest.mark.parametrize("path", RIGGED, ids=lambda p: p.stem)
def test_rigged_model_is_sound(path: Path) -> None:
    gltf = GLTF2().load(str(path))
    if int(path.stem) in NODE_IDLES:  # cut into rigid parts that move whole (Exeggcute's eggs)
        assert not gltf.skins and len(gltf.meshes) > 1
        return
    assert gltf.skins, "no skeleton"
    for skin in gltf.skins:
        assert all(0 <= j < len(gltf.nodes) for j in skin.joints)
        if skin.inverseBindMatrices is not None:
            assert np.isfinite(_read(gltf, skin.inverseBindMatrices)).all()
    prims = list(_skinned(gltf))
    assert prims, "no skinned mesh"
    for pos, jn, w, joints in prims:
        assert np.isfinite(pos).all()
        sums = w.sum(1)
        assert np.allclose(sums, 1.0, atol=0.02), (
            f"{(np.abs(sums - 1) > 0.02).sum()} vertices not fully weighted"
        )
    for clip in gltf.animations:
        for ch in clip.channels:
            assert 0 <= ch.target.node < len(gltf.nodes), (
                f"clip {clip.name!r} targets a missing node"
            )


def test_moltres_tail_is_a_chain() -> None:
    """Moltres' tail was one bone, so it could only swing as a rigid stick."""
    path = RIGGED_DIR / "146.glb"
    if not path.exists():
        pytest.skip("no rigged Moltres")
    driven = _weights_by_bone(GLTF2().load(str(path)))
    assert all(driven.get(f"Tail{i}", 0) > 0 for i in range(1, 5)), driven
    assert "Tail" not in driven


def test_politoed_tongue_has_its_own_chain() -> None:
    """Politoed's tongue sticks out of its mouth: it bends on TongueA1..4, not with the head."""
    path = RIGGED_DIR / "186.glb"
    if not path.exists():
        pytest.skip("no rigged Politoed")
    driven = _weights_by_bone(GLTF2().load(str(path)))
    assert all(driven.get(f"TongueA{i}", 0) > 0 for i in range(1, 5)), driven


@pytest.mark.parametrize("dex", [d for d, plan in traits.BODY_PLAN.items() if plan == "bat"])
def test_bat_face_is_free_of_wing_weight(dex: int) -> None:
    """Nothing between a bat's shoulders follows a wing bone, so a wingbeat can't drag its face."""
    path = RIGGED_DIR / f"{dex}.glb"
    if not path.exists():
        pytest.skip(f"no rigged {dex}")
    gltf = GLTF2().load(str(path))
    for pos, jn, w, joints in _skinned(gltf):
        names = [gltf.nodes[j].name for j in joints]
        ibm = _read(gltf, gltf.skins[0].inverseBindMatrices).reshape(-1, 4, 4).transpose(0, 2, 1)
        at = {n: np.linalg.inv(m)[:3, 3] for n, m in zip(names, ibm)}
        cx = (at["LArm"][0] + at["RArm"][0]) / 2
        inner = np.abs(pos[:, 0] - cx) < 0.8 * abs(at["LArm"][0] - cx)
        wing = np.vectorize(
            lambda j: gltf.nodes[j].name[1:].startswith(("Arm", "Forearm", "Hand", "FeelerW"))
        )(jn)
        leak = (w * wing).sum(1)[inner]
        assert leak.max(initial=0.0) < 0.01, f"{(leak >= 0.01).sum()} face vertices follow a wing"


def test_magneton_sockets_are_separate_idle_specs() -> None:
    # One shared dict for several parts (dict.fromkeys with a dict value) means editing one part's
    # idle would silently change the others. Same values, separate objects.
    sockets = [NODE_IDLES[82][k] for k in ("0", "1", "10", "19")]
    assert all(s == {"bob": 0.03, "period": 3.0} for s in sockets)
    assert len({id(s) for s in sockets}) == len(sockets)
