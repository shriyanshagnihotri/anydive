"""The canvas-only comparison the explorer uses to say its tests were undone."""

from __future__ import annotations

import base64
import struct
import zlib

import pytest

from anydive.draw.explore import canvas_back
from anydive.draw.pixels import PixelError, changed_share, decode_png, same_inside
from anydive.proto import FrameBody, Image, ImageFormat

W, H = 64, 40
WHITE = (255, 255, 255)


def png(
    pixels: list[list[tuple[int, int, int]]], *, filters: tuple[int, ...] = (0, 1, 2, 3, 4)
) -> bytes:
    """An RGB PNG, cycling through every filter type so each is decoded."""
    height, width = len(pixels), len(pixels[0])
    raw = bytearray()
    prev = bytes(width * 3)
    for y, row in enumerate(pixels):
        line = bytes(c for px in row for c in px)
        kind = filters[y % len(filters)]
        raw.append(kind)
        raw += _filter(kind, line, prev)
        prev = line

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw)))
        + chunk(b"IEND", b"")
    )


def _filter(kind: int, line: bytes, prev: bytes) -> bytes:
    bpp, out = 3, bytearray()
    for i, x in enumerate(line):
        a = line[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if kind == 0:
            pred = 0
        elif kind == 1:
            pred = a
        elif kind == 2:
            pred = b
        elif kind == 3:
            pred = (a + b) >> 1
        else:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
        out.append((x - pred) & 0xFF)
    return bytes(out)


def screen(
    *, toolbar: tuple[int, int, int] = (200, 200, 200), strokes: tuple[tuple[int, int], ...] = ()
) -> list[list[tuple[int, int, int]]]:
    """A toolbar in rows 0-7, a white canvas below, black stroke pixels where asked."""
    rows = [[toolbar if y < 8 else WHITE for _ in range(W)] for y in range(H)]
    for x, y in strokes:
        rows[y][x] = (0, 0, 0)
    return rows


CANVAS = (0, 8, W, H)


def frame(data: bytes, tag: str) -> FrameBody:
    return FrameBody(
        frame_id=f"f-{tag}",
        captured_at_us=1,
        display="1",
        width=W,
        height=H,
        hash=tag,
        image=Image(format=ImageFormat.PNG, data=base64.b64encode(data).decode()),
    )


def test_decode_reads_every_filter_type() -> None:
    pixels = [
        [((x * 7 + y) % 256, (x * y) % 256, (255 - x) % 256) for x in range(W)] for y in range(H)
    ]
    decoded = decode_png(png(pixels))
    assert (decoded.width, decoded.height, decoded.channels) == (W, H, 3)
    assert all(decoded.px(x, y) == bytes(pixels[y][x]) for y in range(H) for x in range(W))


def test_a_changed_toolbar_does_not_make_the_canvas_dirty() -> None:
    before, after = png(screen()), png(screen(toolbar=(90, 140, 250)))
    assert same_inside(before, after, CANVAS)
    assert not same_inside(before, after, (0, 0, W, H))


def test_a_stroke_left_on_the_canvas_is_seen() -> None:
    stroke = tuple((x, 20) for x in range(10, 50)) + tuple((x, 21) for x in range(10, 50))
    assert not same_inside(png(screen()), png(screen(strokes=stroke)), CANVAS)


def test_one_stray_pixel_is_noise() -> None:
    assert same_inside(png(screen()), png(screen(strokes=((30, 30),))), CANVAS)


def test_frames_of_different_sizes_are_not_the_same() -> None:
    small = decode_png(png([[WHITE] * 8 for _ in range(8)]))
    assert changed_share(small, decode_png(png(screen())), CANVAS) == 1.0


def test_not_a_png_raises() -> None:
    with pytest.raises(PixelError):
        decode_png(b"GIF89a")


def test_canvas_back_ignores_chrome_but_not_strokes() -> None:
    before = frame(png(screen()), "h1")
    assert canvas_back(before, frame(png(screen(toolbar=(10, 10, 10))), "h2"), CANVAS)
    dirty = tuple((x, 25) for x in range(5, 60)) + tuple((x, 26) for x in range(5, 60))
    assert not canvas_back(before, frame(png(screen(strokes=dirty)), "h3"), CANVAS)


def test_canvas_back_with_jpeg_frames_needs_the_same_hash() -> None:
    before = frame(png(screen()), "h1")
    jpeg = before.model_copy(
        update={"hash": "h9", "image": Image(format=ImageFormat.JPEG, data="")}
    )
    assert not canvas_back(before, jpeg, CANVAS)
    assert canvas_back(before, before.model_copy(update={"image": jpeg.image}), CANVAS)
