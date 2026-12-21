"""Pixel comparison of two frames inside a box, with the standard library only.

The explorer checks that undoing its test strokes left the drawing area as it was. Comparing whole
frame hashes fails for reasons that have nothing to do with the canvas: a tool still highlighted,
a properties panel left open, an enabled undo button. So the check compares the canvas box only,
pixel by pixel, and allows a little noise (anti-aliasing, a blinking caret).

Frames are PNG (the brain asks for PNG in ``ready``). Only 8-bit greyscale, RGB and RGBA without
interlacing are decoded: what the executors send. Anything else raises ``PixelError``.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Final

Box = tuple[int, int, int, int]

_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
#: Bytes per pixel by PNG colour type (8-bit samples).
_CHANNELS: Final = {0: 1, 2: 3, 4: 2, 6: 4}
#: A pixel counts as changed when any channel differs by more than this.
CHANNEL_TOLERANCE: Final = 24
#: The box counts as unchanged when at most this share of its pixels changed.
CHANGED_SHARE: Final = 0.002


class PixelError(ValueError):
    """The image is not a PNG this module can read."""


@dataclass(frozen=True, slots=True)
class Pixels:
    width: int
    height: int
    channels: int
    rows: tuple[bytes, ...]

    def px(self, x: int, y: int) -> bytes:
        start = x * self.channels
        return self.rows[y][start : start + self.channels]


def decode_png(data: bytes, *, max_rows: int | None = None) -> Pixels:
    """Decodes an 8-bit, non-interlaced PNG. With ``max_rows``, stops after that many rows."""
    if not data.startswith(_SIGNATURE):
        raise PixelError("not a PNG")
    pos, idat, header = len(_SIGNATURE), [], None
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if header is None:
        raise PixelError("no IHDR")
    width, height, depth, colour, _, _, interlace = header
    if depth != 8 or interlace != 0 or colour not in _CHANNELS:
        raise PixelError(f"unsupported PNG: depth {depth}, colour {colour}, interlace {interlace}")
    bpp = _CHANNELS[colour]
    raw = zlib.decompress(b"".join(idat))
    stride = width * bpp
    rows: list[bytes] = []
    prev = bytes(stride)
    last = height if max_rows is None else min(height, max_rows)
    for y in range(last):
        start = y * (stride + 1)
        kind, line = raw[start], raw[start + 1 : start + 1 + stride]
        cur = _unfilter(kind, line, prev, bpp)
        rows.append(cur)
        prev = cur
    return Pixels(width, height, bpp, tuple(rows))


def _unfilter(kind: int, line: bytes, prev: bytes, bpp: int) -> bytes:
    if kind == 0:
        return bytes(line)
    if kind == 2:
        return bytes((a + b) & 0xFF for a, b in zip(line, prev, strict=True))
    out = bytearray(line)
    n = len(out)
    if kind == 1:
        for i in range(bpp, n):
            out[i] = (out[i] + out[i - bpp]) & 0xFF
    elif kind == 3:
        for i in range(n):
            left = out[i - bpp] if i >= bpp else 0
            out[i] = (out[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif kind == 4:
        for i in range(n):
            a = out[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out[i] = (out[i] + pred) & 0xFF
    else:
        raise PixelError(f"bad filter {kind}")
    return bytes(out)


def changed_share(a: Pixels, b: Pixels, box: Box, *, step: int = 2) -> float:
    """The share of pixels inside ``box`` (x0, y0, x1, y1, frame pixels) that differ, sampling
    every ``step`` pixels each way. Frames of different sizes count as fully changed."""
    if (a.width, a.height, a.channels) != (b.width, b.height, b.channels):
        return 1.0
    x0, y0 = max(0, box[0]), max(0, box[1])
    x1, y1 = min(a.width, box[2]), min(a.height, box[3], len(a.rows), len(b.rows))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    ch, seen, changed = a.channels, 0, 0
    for y in range(y0, y1, step):
        ra, rb = a.rows[y], b.rows[y]
        if ra[x0 * ch : x1 * ch] == rb[x0 * ch : x1 * ch]:
            seen += len(range(x0, x1, step))
            continue
        for x in range(x0, x1, step):
            seen += 1
            i = x * ch
            if any(abs(ra[i + k] - rb[i + k]) > CHANNEL_TOLERANCE for k in range(min(ch, 3))):
                changed += 1
    return changed / seen if seen else 0.0


def same_inside(a: bytes, b: bytes, box: Box) -> bool:
    """True when two PNG frames look the same inside ``box``, allowing a little noise."""
    rows = box[3]
    pa, pb = decode_png(a, max_rows=rows), decode_png(b, max_rows=rows)
    return changed_share(pa, pb, box) <= CHANGED_SHARE
