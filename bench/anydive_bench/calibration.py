"""Click accuracy against a calibration page (A-9.5).

A layout file (``fixtures/web/calibration.json``) lists targets in page CSS pixels at a fixed
viewport. The calibration task asks for the targets to be clicked in layout order; the i-th click
command of the run is scored against the i-th target. Click coordinates are frame pixels (D-7),
scaled to page pixels by ``viewport.width / frame.width`` of the frame the click was based on.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from anydive_bench.trace import Trace


@dataclass(frozen=True, slots=True)
class Target:
    """A target box in page pixels, top-left origin."""

    id: str
    x: float
    y: float
    w: float
    h: float

    @property
    def centre(self) -> tuple[float, float]:
        """Centre of the box."""
        return self.x + self.w / 2, self.y + self.h / 2


@dataclass(frozen=True, slots=True)
class Layout:
    """Calibration page layout."""

    viewport_width: int
    viewport_height: int
    targets: tuple[Target, ...]


@dataclass(frozen=True, slots=True)
class ClickScore:
    """One scored click: distance to the target centre in page pixels, and whether it hit."""

    target: str
    size: float
    error_px: float
    hit: bool


def parse_layout(raw: Mapping[str, object]) -> Layout:
    """Build a layout from its parsed JSON."""
    vp = raw["viewport"]
    targets = raw["targets"]
    if not isinstance(vp, Mapping) or not isinstance(targets, list):
        raise ValueError("layout needs viewport and targets")
    return Layout(
        viewport_width=int(vp["width"]),
        viewport_height=int(vp["height"]),
        targets=tuple(
            Target(str(t["id"]), float(t["x"]), float(t["y"]), float(t["w"]), float(t["h"]))
            for t in targets
        ),
    )


def load_layout(path: Path) -> Layout:
    """Read a layout file."""
    return parse_layout(json.loads(path.read_text(encoding="utf-8")))


def score_clicks(
    clicks: Sequence[tuple[float, float]], scale: float, layout: Layout
) -> list[ClickScore]:
    """Score the i-th click (frame pixels) against the i-th target. Extra clicks are ignored;
    a target without a click is not scored (the task fails its assertions instead)."""
    out: list[ClickScore] = []
    for (fx, fy), t in zip(clicks, layout.targets, strict=False):
        px, py = fx * scale, fy * scale
        cx, cy = t.centre
        hit = t.x <= px <= t.x + t.w and t.y <= py <= t.y + t.h
        out.append(ClickScore(t.id, min(t.w, t.h), math.hypot(px - cx, py - cy), hit))
    return out


def clicks_from_trace(trace: Trace) -> list[tuple[tuple[float, float], float | None]]:
    """Click points in command order, each with the width of the frame it was based on."""
    widths = {f.frame_id: f.width for f in trace.frames}
    out: list[tuple[tuple[float, float], float | None]] = []
    for c in trace.commands:
        if str(c.type) != "click":
            continue
        args = json.loads(c.args_json)
        width = widths.get(c.based_on_frame or "")
        out.append(((float(args["x"]), float(args["y"])), float(width) if width else None))
    return out


def score_trace(trace: Trace, layout: Layout) -> list[ClickScore]:
    """Score a calibration run. A click whose frame is unknown is taken at scale 1."""
    clicks = clicks_from_trace(trace)
    scores: list[ClickScore] = []
    for i, ((x, y), width) in enumerate(clicks[: len(layout.targets)]):
        scale = layout.viewport_width / width if width else 1.0
        sub = Layout(layout.viewport_width, layout.viewport_height, (layout.targets[i],))
        scores.extend(score_clicks([(x, y)], scale, sub))
    return scores
