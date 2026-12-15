"""Paint a bold brow marking on a model's face (Farfetch'd: its stern black V-shaped unibrow,
which the rip only has as two faint smudges at the ends of the forehead).

face_fill_blender.py (with REGION) has put the face patch and the forehead faces around it on
one texture island, a front projection in a strip below the rip's art, and kept each face's old
UVs as TEXCOORD_1. Here the texture grows that strip, every strip texel takes its face's colour
from the old UVs (so nothing changes yet), the area around the island is padded with the
island's own colours (texture filtering at its edge pulls in nothing else), the rip's faint
marks are filled in from the colours around them, and the brow is painted: a thick polyline in
front view (x across, y up, glTF metres), with a soft edge. TEXCOORD_1 is dropped.
Rewrites assets/rigged/<id>.glb in place. (A shiny swap would put a texture of the old layout on
these UVs: only for models without a shiny rip.)

usage: PYTHONPATH=. uv run python tools/blender/brow.py 83
"""

import io
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from pygltflib import GLTF2, BufferView

BACKEND = Path(__file__).resolve().parents[2]
BROWS = {
    83: {
        "material": "Body",
        # A sharp V dipping between the eyes.
        "line": [(-0.27, 1.585), (0.0, 1.44), (0.27, 1.585)],
        "thickness": 0.065,
        "rgb": (28, 22, 20),
        "upscale": 4,  # the rip's 512x256 art, so the brow's edge stays crisp
        "art": 0.5,  # the rip's art keeps the top half of the texture (face_fill_blender.ART)
        "erase_below": 450,  # island texels darker than this (R+G+B; head colour ~504): the old marks
        "skin_tolerance": 60,  # R+G+B distance from the median island colour counted as skin
        "skin_blur": 16,  # box radius in texels (three passes: ~a 28-texel Gaussian)
    },
}
DT = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def seg_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    t = np.clip(((p - a) @ ab) / (ab @ ab), 0.0, 1.0)
    return np.linalg.norm(p - (a + t[:, None] * ab), axis=1)


def blur(x: np.ndarray, r: int) -> np.ndarray:
    """Three box blurs of radius r (close to a Gaussian), edges clamped."""
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(x, pad, mode="edge"), axis=axis)
            hi = np.take(c, np.arange(2 * r + 1, c.shape[axis]), axis=axis)
            lo = np.take(c, np.arange(0, c.shape[axis] - 2 * r - 1), axis=axis)
            x = (hi - lo) / (2 * r + 1)
    return x


def grow_fill(rgb: np.ndarray, known: np.ndarray, region: np.ndarray, passes: int) -> None:
    """Fill the unknown texels of `region` from the edges inward with their known neighbours'
    average (in place); what is still unknown after `passes` takes the mean known colour."""
    known = known.copy()
    for _ in range(passes):
        todo = region & ~known
        if not todo.any():
            return
        acc = np.zeros_like(rgb)
        cnt = np.zeros(known.shape)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
            k = np.roll(np.roll(known, dy, 0), dx, 1)
            acc += np.roll(np.roll(rgb, dy, 0), dx, 1) * k[..., None]
            cnt += k
        grow = todo & (cnt > 0)
        rgb[grow] = acc[grow] / cnt[grow][..., None]
        known |= grow
    rest = region & ~known
    if rest.any():
        rgb[rest] = rgb[known & region].mean(0)


def main() -> None:
    dex = int(sys.argv[1])
    cfg = BROWS[dex]
    path = BACKEND / "assets" / "rigged" / f"{dex}.glb"
    gltf = GLTF2().load(str(path))
    blob = bytearray(gltf.binary_blob() or b"")

    def acc(i: int) -> np.ndarray:
        a = gltf.accessors[i]
        v = gltf.bufferViews[a.bufferView]
        start = (v.byteOffset or 0) + (a.byteOffset or 0)
        n = NC[a.type]
        size = a.count * n * np.dtype(DT[a.componentType]).itemsize
        return np.frombuffer(bytes(blob[start : start + size]), DT[a.componentType]).reshape(
            a.count, n
        )

    prim = next(
        p
        for m in gltf.meshes
        for p in m.primitives
        if gltf.materials[p.material].name == cfg["material"]
    )
    if prim.attributes.TEXCOORD_1 is None:
        sys.exit("no TEXCOORD_1: run face_fill_blender.py with REGION first")
    P, UV, OLD = (
        acc(prim.attributes.POSITION),
        acc(prim.attributes.TEXCOORD_0),
        acc(prim.attributes.TEXCOORD_1),
    )
    tris = acc(prim.indices).reshape(-1, 3)
    pbr = gltf.materials[prim.material].pbrMetallicRoughness
    texture = gltf.textures[pbr.baseColorTexture.index]
    source = (
        texture.source
        if texture.source is not None
        else texture.extensions["EXT_texture_webp"]["source"]
    )
    image = gltf.images[source]
    view = gltf.bufferViews[image.bufferView]
    start = view.byteOffset or 0
    art = Image.open(io.BytesIO(bytes(blob[start : start + view.byteLength]))).convert("RGBA")
    k = cfg["upscale"]
    art = np.asarray(art.resize((art.width * k, art.height * k), Image.LANCZOS)).astype(np.float64)
    ah, W = art.shape[:2]
    H = round(ah / cfg["art"])
    a = np.zeros((H, W, 4))
    a[:ah] = art
    a[ah:, :, 3] = 255

    # The island: every strip texel near a strip face gets that face's position and old UV (from
    # the face it is most inside of); texels inside a face are "exact".
    strip = np.zeros((H, W), bool)
    exact = np.zeros((H, W), bool)
    best = np.full((H, W), -np.inf)
    pos = np.zeros((H, W, 3))
    old = np.zeros((H, W, 2))
    island = (UV[tris][:, :, 1] >= cfg["art"] - 1e-4).all(1)
    for t in tris[island]:
        T = UV[t] * [W, H]
        x0, y0 = np.floor(T.min(0) - 6).astype(int)
        x1, y1 = np.ceil(T.max(0) + 6).astype(int)
        X, Y = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        Q = np.stack([X.ravel() + 0.5, Y.ravel() + 0.5], 1)
        M = np.array([T[1] - T[0], T[2] - T[0]]).T
        if abs(np.linalg.det(M)) < 1e-9:
            continue
        l12 = np.linalg.solve(M, (Q - T[0]).T).T
        bary = np.column_stack([1 - l12.sum(1), l12])
        score = bary.min(1)
        xs, ys = np.clip(X.ravel(), 0, W - 1), np.clip(Y.ravel(), ah, H - 1)
        take = score > best[ys, xs]
        xs, ys, b = xs[take], ys[take], bary[take]
        best[ys, xs] = score[take]
        pos[ys, xs] = b @ P[t]
        old[ys, xs] = b @ OLD[t]
        strip[ys, xs] = True
        exact[ys, xs] |= score[take] >= 0
    # Island colours from the old UVs (exact texels), then padded outward over the whole strip.
    rgb = a[..., :3]
    oy = np.clip((old[..., 1] * ah).astype(int), 0, ah - 1)
    ox = np.clip((old[..., 0] * W).astype(int), 0, W - 1)
    rgb[exact] = art[oy[exact], ox[exact], :3]
    below = np.zeros((H, W), bool)
    below[ah:] = True
    # The rip's faint marks: dark island texels away from the brow, filled from around them.
    line = [np.array(q) for q in cfg["line"]]
    half = cfg["thickness"] / 2
    d = np.full((H, W), np.inf)
    d[strip] = np.min(
        [seg_dist(pos[strip][:, :2], line[i], line[i + 1]) for i in range(len(line) - 1)], axis=0
    )
    marks = exact & (rgb.sum(2) < cfg["erase_below"])
    grow_fill(rgb, exact & ~marks, exact, passes=60)
    # The skin is one colour by design, but the rip's islands differ by a few levels and the
    # filled marks leave streaks: blur the near-skin texels among themselves (normalised by the
    # mask, so nothing else bleeds in), keeping only broad shading.
    ref = np.median(rgb[exact], 0)
    skin = exact & (np.abs(rgb - ref).sum(2) < cfg["skin_tolerance"])
    wsum = blur(skin.astype(np.float64), cfg["skin_blur"])
    soft = np.stack([blur(rgb[..., ch] * skin, cfg["skin_blur"]) for ch in range(3)], -1)
    ok = skin & (wsum > 1e-3)
    rgb[ok] = soft[ok] / wsum[ok][..., None]
    grow_fill(rgb, exact, below, passes=40)
    # The brow, with a soft edge (strip texels only: the island and its padding).
    edge = 0.25 * half
    cover = np.where(strip, np.clip((half - d) / edge + 0.5, 0.0, 1.0), 0.0)
    rgb[:] = (
        rgb * (1 - cover[..., None]) + np.array(cfg["rgb"], dtype=np.float64) * cover[..., None]
    )

    out = io.BytesIO()
    Image.fromarray(a.round().clip(0, 255).astype(np.uint8), "RGBA").save(
        out, "WEBP" if image.mimeType == "image/webp" else "PNG", lossless=True
    )
    while len(blob) % 4:
        blob.append(0)
    gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=out.tell()))
    blob.extend(out.getvalue())
    image.bufferView = len(gltf.bufferViews) - 1
    prim.attributes.TEXCOORD_1 = None
    gltf.buffers[0].byteLength = len(blob)
    gltf.set_binary_blob(bytes(blob))
    gltf.save_binary(str(path))
    print(
        {
            "dex": dex,
            "island_faces": int(island.sum()),
            "old_marks_filled": int(marks.sum()),
            "brow_texels": int((cover > 0.5).sum()),
            "texture": f"{W}x{H}",
        }
    )


if __name__ == "__main__":
    main()
