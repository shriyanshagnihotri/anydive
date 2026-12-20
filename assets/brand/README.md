# Brand assets

| File | What | Source |
| --- | --- | --- |
| `mascot.png` | Original mascot: blue and white robot diver swimming out of an app window, app icons orbiting it. 1024 × 1024. | Provided by the owner on 2026-12-20 (converted from JPEG, no embedded metadata). |
| `icon-512.png` | Square icon, 512 × 512. The mascot cropped to a square and scaled down. | Derived from `mascot.png` by `build.py`. |
| `social-card.png` | Social preview card, 1280 × 640. Mascot, wordmark and tagline. Use it as the GitHub social preview. | Derived from `mascot.png` by `build.py`. |
| `header.png` | README header, 1600 × 400, shown at 800 px wide. Mascot, wordmark and tagline. | Derived from `mascot.png` by `build.py`. |
| `build.py` | Script that samples the palette and writes the three derived images. | A-11.1. |

## Provenance and licence

**Open before the repo goes public (handover, Brand and mascot):** record where the mascot image came from
(who or what made it) and the licence it is used under.

The derived images inherit whatever provenance and licence `mascot.png` has. They add only:

- Text set in Aileron Regular by Sora Sagano, released under CC0 1.0. Pillow bundles it as its default
  FreeType font.
- Flat shapes and colours from the palette below.

## Palette

Sampled from `mascot.png` by `build.py`. Each value is the per-channel median of the pixels that match a
hue, saturation and lightness rule (the rules are in `PALETTE_RULES` in `build.py`).

| Name | Hex | Where it comes from | Use |
| --- | --- | --- | --- |
| Deep blue | `#1B3F62` | Dark shading of the helmet, visor and fins | Wordmark, headings, primary text on light backgrounds |
| Mid blue | `#5590C1` | Fins and body panels | Secondary text, links, accents |
| Cyan glow | `#6FD9E9` | Visor eyes and the glow around the window | Highlights and rules. Not for text on white: contrast is too low |
| Light grey | `#DBE1E6` | Metal body panels | Borders, panels, secondary backgrounds |
| White | `#FEFEFE` | Image background | Page and card background. Matches the mascot's own background so it blends |

Deep blue on white has a contrast ratio of about 11:1. Mid blue on white is about 3.4:1, so use it for large
text only.

## Rebuilding

From the repo root:

```sh
uv run --with 'pillow==13.0.0' python assets/brand/build.py
```

It prints the palette and overwrites `icon-512.png`, `social-card.png` and `header.png`.

Pillow (HPND licence) is used only as a local build tool for these images. It is not a dependency of AnyDive,
is not installed by `make setup`, and nothing from it ships with the product apart from the rendered pixels
of the CC0 font above.
