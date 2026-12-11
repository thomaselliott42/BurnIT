"""Draw BurnIT's app icon and save it in each system's format (png, ico, icns).

    python packaging/make_icons.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
SIZE = 1024
STOPS = ["#E9EBF2", "#B9C6FF", "#FFD3EC", "#CFFAF0", "#FFF4B8", "#E9EBF2", "#C9B8FF", "#FFD3EC", "#E9EBF2"]


def rgb(hex_color: str) -> tuple[int, int, int]:
    return tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def iridescent(angle: float) -> tuple[int, int, int]:
    """The app's conic gradient, starting at 210 degrees."""
    t = ((angle - 210) % 360) / 360 * (len(STOPS) - 1)
    i = int(t)
    return mix(rgb(STOPS[i]), rgb(STOPS[min(i + 1, len(STOPS) - 1)]), t - i)


def draw() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    # A rounded square in the accent blue, a little lighter at the top.
    tile = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    top, bottom = rgb("#4A63FF"), rgb("#2234D6")
    grad = Image.new("RGBA", (SIZE, SIZE))
    gp = grad.load()
    for y in range(SIZE):
        c = mix(top, bottom, y / SIZE)
        for x in range(SIZE):
            gp[x, y] = (*c, 255)
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle((92, 92, SIZE - 92, SIZE - 92), radius=200, fill=255)
    tile.paste(grad, (0, 0), mask)
    shadow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((92, 112, SIZE - 92, SIZE - 72), radius=200, fill=(10, 14, 60, 120))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
    img.alpha_composite(tile)

    # The disc: iridescent, with a clear hub.
    cx = cy = SIZE / 2
    outer, hub, hole = 330, 92, 38
    disc = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    dp = disc.load()
    for y in range(int(cy - outer) - 2, int(cy + outer) + 3):
        for x in range(int(cx - outer) - 2, int(cx + outer) + 3):
            dx, dy = x + 0.5 - cx, y + 0.5 - cy
            r = math.hypot(dx, dy)
            if r > outer + 1 or r < hole - 1:
                continue
            edge = min(1.0, max(0.0, outer + 0.5 - r)) * min(1.0, max(0.0, r - hole + 0.5))
            if r < hub:
                c = (255, 255, 255) if r > hub - 26 else (215, 219, 231)
            else:
                c = iridescent(math.degrees(math.atan2(dx, -dy)) % 360)
                ring = 0.5 + 0.5 * math.cos(r / 3.2)  # faint grooves
                c = mix(c, (255, 255, 255), 0.06 * ring)
            dp[x, y] = (*c, round(255 * edge))
    img.alpha_composite(disc)

    # A pink laser dot near the edge, with a soft glow.
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    lx, ly = cx + 250, cy - 40
    ImageDraw.Draw(glow).ellipse((lx - 46, ly - 46, lx + 46, ly + 46), fill=(255, 79, 163, 150))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(14)))
    ImageDraw.Draw(img).ellipse((lx - 24, ly - 24, lx + 24, ly + 24), fill=(255, 79, 163, 255))
    return img


def main() -> None:
    icon = draw()
    icon.save(HERE / "icon.png")
    icon.resize((512, 512), Image.LANCZOS).save(HERE / "icon-512.png")
    icon.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    try:
        icon.save(HERE / "icon.icns")
    except Exception as e:  # Pillow builds without icns writing: build.sh makes it with iconutil instead
        print("icns not written:", e)
    print("icons written to", HERE)


if __name__ == "__main__":
    main()
