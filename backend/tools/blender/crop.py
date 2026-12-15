"""crop.py out.png id1 id2 ... -> crop each cmp_<id>.png to its models and tile them."""

import sys

import numpy as np
from PIL import Image

tiles = []
for d in sys.argv[2:]:
    im = Image.open(f"cmp_{d}.png").convert("RGB")
    a = np.asarray(im).astype(int)
    mask = np.abs(a - a[0, 0]).sum(2) > 30
    ys, xs = np.nonzero(mask)
    pad = 6
    box = (
        max(xs.min() - pad, 0),
        max(ys.min() - pad, 0),
        min(xs.max() + pad, im.width),
        min(ys.max() + pad, im.height),
    )
    t = im.crop(box)
    t = t.resize((int(t.width * 360 / t.height), 360))
    tiles.append(t)
sheet = Image.new("RGB", (sum(t.width for t in tiles) + 10 * len(tiles), 360), (60, 60, 60))
x = 0
for t in tiles:
    sheet.paste(t, (x, 0))
    x += t.width + 10
sheet.save(sys.argv[1])
