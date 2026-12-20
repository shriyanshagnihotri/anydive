"""Build the derived brand assets and sample the palette from mascot.png (A-11.1).

Run from the repo root:

    uv run --with 'pillow==13.0.0' python assets/brand/build.py

Pillow (HPND licence) is a build-time tool only. It is not a dependency of AnyDive.
The text on the social card and header uses Aileron Regular, the CC0 font that
Pillow bundles as its default FreeType font.
"""

from __future__ import annotations

import colorsys
import statistics
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "mascot.png"

# Square around the mascot, window and orbiting icons (content bbox is about 145,201 to 863,904).
MASCOT_BOX = (114, 162, 894, 942)

Pixel = tuple[int, int, int]


def _hls(p: Pixel) -> tuple[float, float, float]:
    h, lum, s = colorsys.rgb_to_hls(*(c / 255 for c in p))
    return h * 360, lum, s


# Each palette entry is the per-channel median of the pixels that match its rule.
PALETTE_RULES: dict[str, Callable[[float, float, float], bool]] = {
    "deep_blue": lambda h, lum, s: 195 <= h <= 225 and s > 0.45 and 0.12 < lum < 0.35,
    "mid_blue": lambda h, lum, s: 200 <= h <= 215 and s > 0.4 and 0.45 < lum < 0.6,
    "cyan_glow": lambda h, lum, s: 172 <= h <= 195 and s > 0.6 and 0.45 < lum < 0.72,
    "light_grey": lambda h, lum, s: s < 0.2 and 0.78 < lum < 0.9,
    "white": lambda h, lum, s: lum > 0.98,
}


def sample_palette(im: Image.Image) -> dict[str, Pixel]:
    """Return the median colour of each palette group in ``im``."""
    groups: dict[str, list[Pixel]] = {name: [] for name in PALETTE_RULES}
    for p in im.get_flattened_data():
        h, lum, s = _hls(p)
        for name, rule in PALETTE_RULES.items():
            if rule(h, lum, s):
                groups[name].append(p)
                break
    out: dict[str, Pixel] = {}
    for name, pixels in groups.items():
        r, g, b = (int(statistics.median(px[i] for px in pixels)) for i in range(3))
        out[name] = (r, g, b)
    return out


def hexcode(p: Pixel) -> str:
    return "#{:02X}{:02X}{:02X}".format(*p)


def mascot_square(im: Image.Image, size: int) -> Image.Image:
    return im.crop(MASCOT_BOX).resize((size, size), Image.Resampling.LANCZOS)


def banner(
    im: Image.Image,
    pal: dict[str, Pixel],
    width: int,
    height: int,
    title: int,
    tagline: list[str],
    art_scale: float = 1.0,
) -> Image.Image:
    """Mascot on the left, wordmark and tagline on the right, on the mascot's white."""
    card = Image.new("RGB", (width, height), pal["white"])
    art_px = int(height * art_scale)
    card.paste(mascot_square(im, art_px), (int(height * 0.04), (height - art_px) // 2))
    draw = ImageDraw.Draw(card)
    x = art_px + int(height * 0.1)
    big = ImageFont.load_default(title)
    size = int(title * 0.34)
    small = ImageFont.load_default(size)
    ty = int(height * 0.5) - title - (len(tagline) - 1) * size // 2
    draw.text((x, ty), "AnyDive", font=big, fill=pal["deep_blue"])
    bar_y = ty + int(title * 1.3)
    draw.rectangle(
        (x + 4, bar_y, x + int(title * 1.6), bar_y + max(3, title // 18)), pal["cyan_glow"]
    )
    for i, line in enumerate(tagline):
        y = bar_y + int(title * 0.32) + i * int(size * 1.35)
        if draw.textlength(line, font=small) > width - x - height * 0.08:
            raise ValueError(f"tagline line does not fit: {line!r}")
        draw.text((x + 2, y), line, font=small, fill=pal["mid_blue"])
    return card


def main() -> None:
    im = Image.open(SOURCE).convert("RGB")
    pal = sample_palette(im)
    for name, p in pal.items():
        print(f"{name:11} {hexcode(p)}")

    one_line = ["Operate desktop and browser apps from a text instruction"]
    two_lines = ["Operate desktop and browser", "apps from a text instruction"]
    mascot_square(im, 512).save(HERE / "icon-512.png", optimize=True)
    banner(im, pal, 1280, 640, 120, two_lines, art_scale=0.86).save(
        HERE / "social-card.png", optimize=True
    )
    # Drawn at 2x and shown at 800 px wide in the README.
    banner(im, pal, 1600, 400, 104, one_line).save(HERE / "header.png", optimize=True)


if __name__ == "__main__":
    main()
