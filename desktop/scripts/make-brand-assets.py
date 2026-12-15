"""Draw the desktop icon and the installer animation from the app's Poké Ball mark.

The geometry is the title-bar mark in frontend/src/components/nav.tsx (a 24-unit SVG), drawn with
Pillow at high resolution and scaled down. The outputs are committed, so a build never runs this:

    cd backend && uv run python ../desktop/scripts/make-brand-assets.py

Writes desktop/assets/pokebot.ico (Windows, 16-256 px), pokebot.icns (macOS) and installing.gif
(Squirrel's install window).
"""

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "assets"
VOID = (7, 10, 26)  # --color-void
RED = (255, 77, 109)  # the mark's top half
WHITE = (244, 246, 255)
CYAN = (92, 225, 230)  # --color-cyan


def ball(size: int, angle: float = 0.0) -> Image.Image:
    """The mark on a transparent square, `size` px, rotated by `angle` degrees."""
    s = size * 4  # supersample, then scale down for smooth edges
    u = s / 24  # one SVG unit
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = 11 * u
    c = 12 * u
    box = (c - r, c - r, c + r, c + r)
    line = max(1, round(1.5 * u))
    d.ellipse(box, fill=WHITE)
    d.pieslice(box, 180, 360, fill=RED)
    d.ellipse(box, outline=VOID, width=line)
    d.rectangle((c - r, c - line / 2, c + r, c + line / 2), fill=VOID)
    for radius, width in ((3.6, line), (1.4, max(1, round(0.8 * u)))):
        rr = radius * u
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=WHITE, outline=VOID, width=width)
    if angle:
        img = img.rotate(angle, resample=Image.BICUBIC)
    return img.resize((size, size), Image.LANCZOS)


def icon() -> None:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    big = ball(256)
    big.save(
        OUT / "pokebot.ico", sizes=[(n, n) for n in sizes], append_images=[ball(n) for n in sizes]
    )
    # macOS app icon (Finder, Dock). Apple's grid leaves a margin round the artwork.
    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    canvas.alpha_composite(ball(824), (100, 100))
    canvas.save(OUT / "pokebot.icns")


def installing_gif() -> None:
    """A dark card with the mark doing a short wobble, and a cyan glow that breathes."""
    w, h, size = 360, 240, 96
    frames = []
    count = 36
    for i in range(count):
        t = i / count
        wobble = 14 * math.sin(2 * math.pi * t) * (1 if t < 0.5 else 0.35)
        glow = 0.45 + 0.35 * (0.5 + 0.5 * math.sin(2 * math.pi * t))
        frame = Image.new("RGBA", (w, h), VOID + (255,))
        halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        cx, cy, rr = w // 2, h // 2, size * 0.62
        hd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=CYAN + (int(255 * glow * 0.5),))
        frame.alpha_composite(halo.filter(ImageFilter.GaussianBlur(18)))
        mark = ball(size, wobble)
        frame.alpha_composite(mark, (cx - size // 2, cy - size // 2))
        frames.append(frame.convert("RGB").convert("P", palette=Image.ADAPTIVE, colors=128))
    frames[0].save(
        OUT / "installing.gif",
        save_all=True,
        append_images=frames[1:],
        duration=50,
        loop=0,
        optimize=True,
    )


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    icon()
    installing_gif()
    for f in sorted(OUT.iterdir()):
        print(f.name, f.stat().st_size, "bytes")
