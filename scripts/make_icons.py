"""Draw the app icons (a steno pad) into src/steno/static/.

    uv run --with pillow python scripts/make_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent.parent / "src/steno/static"
GREEN, PAPER, LINE, MARGIN, WIRE = "#2f5d50", "#f7f5f0", "#b9cfc6", "#c2603a", "#1f1e1c"
N = 2048  # drawn large, then scaled down


def draw(pad: float, rounded: bool) -> Image.Image:
    """The pad's height is `pad` of the icon. Maskable icons are full-bleed squares."""
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, N - 1, N - 1), radius=N * 0.22 if rounded else 0, fill=GREEN)
    h = N * pad
    w = h * 0.74
    x0, y0 = (N - w) / 2, (N - h) / 2 + h * 0.03
    x1, y1 = x0 + w, y0 + h * 0.97
    d.rounded_rectangle((x0, y0, x1, y1), radius=h * 0.05, fill=PAPER)
    t = h * 0.022
    for i in range(5):
        y = y0 + h * (0.29 + i * 0.135)
        d.rectangle((x0 + w * 0.09, y, x1 - w * 0.09, y + t), fill=LINE)
    # Gregg-ruled pads have a line down the middle.
    d.rectangle((N / 2 - t / 2, y0 + h * 0.2, N / 2 + t / 2, y1 - h * 0.06), fill=MARGIN)
    for i in range(6):
        x = x0 + w * (0.13 + i * 0.148)
        d.rounded_rectangle((x - t, y0 - h * 0.06, x + t, y0 + h * 0.09), radius=t, fill=WIRE)
    return img


def save(img: Image.Image, name: str, size: int) -> None:
    img.resize((size, size), Image.LANCZOS).save(OUT / name, optimize=True)


save(draw(0.72, True), "icon-192.png", 192)
save(draw(0.72, True), "icon-512.png", 512)
save(draw(0.56, False), "icon-maskable-512.png", 512)
save(draw(0.66, False).convert("RGB"), "apple-touch-icon.png", 180)
