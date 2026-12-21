"""Hands for the drawing phase: macro steps, gestures and undo over the chain ``Actuator``.

Controls are found by accessibility readback each time a ``click`` step runs, so nothing
depends on a remembered position. Pointer commands are based on the newest frame; one rejected
as ``stale_frame`` is sent again on a newer frame (twice at most).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from anydive.chain.ground import Candidate, flatten
from anydive.chain.runner import Actuator
from anydive.draw.card import Box, Step
from anydive.proto import (
    CommandType,
    FrameBody,
    InspectArgs,
    Region,
    ResultBody,
    ResultErrorCode,
    ResultStatus,
)

FIND_S: Final = 2.5
"""How long a control that a click should open is looked for: a slow or throttled page
can take over a second to show a popup."""

__all__ = ["DrawError", "Hands", "Tally", "controls", "union"]

_RETRIES: Final = 2
_REACT_S: Final = 0.35
_MAX_NODES: Final = 2000


class DrawError(Exception):
    """A step could not be carried out (a control not found, a command failed)."""


@dataclass(slots=True)
class Tally:
    """Commands sent and how they ended (C-2 results)."""

    sent: int = 0
    succeeded: int = 0
    stale: int = 0
    failed: list[str] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        return self.succeeded / self.sent if self.sent else 1.0


def controls(nodes: Iterable[Mapping[str, Any]]) -> list[Candidate]:
    """Named nodes with bounds, from a readback payload."""
    return [c for c in flatten(list(nodes)) if c.name.strip()]


def union(regions: Sequence[Region]) -> Box | None:
    """The bounding box of ``regions``."""
    if not regions:
        return None
    return (
        min(r.x for r in regions),
        min(r.y for r in regions),
        max(r.x + r.width for r in regions),
        max(r.y + r.height for r in regions),
    )


class Hands:
    """Sends the drawing phase's commands through the loop."""

    def __init__(self, io: Actuator, *, react_s: float = _REACT_S) -> None:
        self.io = io
        self.tally = Tally()
        self._react_s = react_s
        self._batch: str | None = None
        self._batch_n = 0

    # --- readback -----------------------------------------------------------------------------

    async def read(self, name: str | None = None) -> list[Candidate]:
        args: dict[str, Any] = {"kind": "accessibility", "max_nodes": _MAX_NODES}
        if name:
            args["query"] = {"name": name}
        frame = self.io.latest_frame()
        rb = await self.io.inspect(InspectArgs.model_validate(args), frame)
        found = controls(rb.payload.get("nodes") or [])
        scale = self.io.scale(frame) if frame is not None else 1.0
        if scale == 1.0:
            return found
        return [
            Candidate(
                c.role,
                c.name,
                round(c.x * scale),
                round(c.y * scale),
                max(1, round(c.width * scale)),
                max(1, round(c.height * scale)),
                c.value,
                c.states,
            )
            for c in found
        ]

    async def find(self, role: str, name: str, within_s: float = FIND_S) -> Candidate:
        """The control with this name and, when given, exactly this role. A control a popup
        is still opening is read again until ``within_s``; another role never stands in."""
        deadline = time.monotonic() + within_s
        while True:
            found = await self.read(name)
            same = [c for c in found if not role or c.role == role]
            hits = [c for c in same if c.name.strip() == name] or [
                c for c in same if c.name.strip().lower() == name.lower()
            ]
            if hits:
                return hits[0]
            if time.monotonic() >= deadline:
                raise DrawError(f"no control named {name!r}" + (f" ({role})" if role else ""))
            await asyncio.sleep(0.1)

    # --- commands -----------------------------------------------------------------------------

    def begin(self, name: str) -> None:
        """Send the next commands as one batch: the executor never rejects a command as stale
        for a change its own batch made (RFC 0010), such as a line's preview."""
        self._batch_n += 1
        self._batch = f"{name}-{self._batch_n}"

    def end(self) -> None:
        self._batch = None

    async def act(self, ctype: CommandType, args: dict[str, Any], note: str) -> ResultBody:
        pointer = ctype in (CommandType.CLICK, CommandType.DRAG, CommandType.MOVE)
        for attempt in range(_RETRIES + 1):
            before = self.io.latest_frame()
            self.tally.sent += 1
            result = await self.io.act(ctype, args, None, note, secure=False, batch=self._batch)
            if result.status is ResultStatus.SUCCEEDED:
                self.tally.succeeded += 1
                return result
            stale = result.error_code is ResultErrorCode.STALE_FRAME
            if stale:
                self.tally.stale += 1
            if not (pointer and stale) or attempt == _RETRIES:
                self.tally.failed.append(f"{ctype} {result.error_code}")
                raise DrawError(f"{note}: {result.error_code} {result.detail or ''}".strip())
            await self.io.wait_frame(before, self._react_s)
            if self._batch is not None:
                self.begin(self._batch.rsplit("-", 1)[0])  # a rejected batch is halted
        raise DrawError(note)  # unreachable

    async def press(self, keys: Sequence[str], note: str = "press") -> None:
        await self.act(CommandType.PRESS, {"keys": list(keys)}, note)

    async def click(self, x: int, y: int, note: str = "click") -> None:
        await self.act(CommandType.CLICK, {"x": x, "y": y, "button": "left", "count": 1}, note)

    async def drag(self, a: tuple[int, int], b: tuple[int, int], note: str = "drag") -> None:
        args = {"from": {"x": a[0], "y": a[1]}, "to": {"x": b[0], "y": b[1]}, "button": "left"}
        await self.act(CommandType.DRAG, args, note)

    async def stroke(
        self, points: Sequence[tuple[int, int]], duration_ms: int, note: str = "stroke"
    ) -> None:
        """One drag through every point with the button held (RFC 0009)."""
        args: dict[str, Any] = {
            "from": {"x": points[0][0], "y": points[0][1]},
            "to": {"x": points[-1][0], "y": points[-1][1]},
            "button": "left",
            "duration_ms": duration_ms,
        }
        if len(points) > 2:
            args["path"] = [{"x": x, "y": y} for x, y in points[1:-1]]
        await self.act(CommandType.DRAG, args, note)

    async def type(self, text: str, note: str = "type") -> None:
        await self.act(CommandType.TEXT, {"text": text}, note)

    async def settle(self, within_s: float | None = None) -> FrameBody | None:
        """Wait briefly for the screen to show the last command; return the newest frame."""
        frame = self.io.latest_frame()
        await self.io.wait_frame(frame, self._react_s if within_s is None else within_s)
        return self.io.latest_frame()

    async def quiet(self, quiet_s: float = 1.0, cap_s: float = 10.0) -> FrameBody | None:
        """Wait until no new frame comes for ``quiet_s`` (a page done loading), up to ``cap_s``."""
        deadline = time.monotonic() + cap_s
        while time.monotonic() < deadline:
            frame = self.io.latest_frame()
            await self.io.wait_frame(frame, min(quiet_s, max(0.05, deadline - time.monotonic())))
            if self.io.latest_frame() is frame:
                break
        return self.io.latest_frame()

    async def run(
        self,
        steps: Sequence[Step],
        *,
        values: Mapping[str, str] | None = None,
        draw: Any = None,
        note: str = "macro",
    ) -> None:
        """Run macro steps. ``values`` fill ``$hex``/``$text``; ``draw`` is awaited at ``draw``."""
        for step in steps:
            if step.op == "press":
                await self.press(step.keys, f"{note}: {step.describe()}")
            elif step.op == "click":
                target = await self.find(step.role, step.name)
                x, y = target.center
                await self.click(x, y, f"{note}: {step.describe()}")
                # a popup opening: the next step finds its controls by readback, which waits
                # for them; within one batch the executor never calls the change stale
                await self.settle(0.1)
            elif step.op == "set":
                target = await self.find(step.role, step.name)
                x, y = target.center
                # three clicks select a field's whole text, on every platform
                args = {"x": x, "y": y, "button": "left", "count": 3}
                await self.act(CommandType.CLICK, args, f"{note}: {step.describe()}")
                await self.type(_fill(step.text, values or {}), f"{note}: type")
            elif step.op == "type":
                await self.type(_fill(step.text, values or {}), f"{note}: type")
            elif step.op == "wait":
                await asyncio.sleep(step.ms / 1000)
            elif step.op == "draw" and draw is not None:
                await draw()

    async def undo_to(
        self,
        baseline: str,
        undo: Sequence[Step],
        cap: int,
        back: Callable[[FrameBody], bool] | None = None,
    ) -> int:
        """Undo until the frame is the ``baseline`` frame again (same hash, or ``back`` says so),
        nothing changes any more, or ``cap`` undos. Returns how many undos were sent."""
        sent = 0
        while sent < cap:
            frame = self.io.latest_frame()
            if frame is not None and (frame.hash == baseline or (back is not None and back(frame))):
                break
            await self.run(undo, note="undo")
            sent += 1
            await self.io.wait_frame(frame, 0.6)
            if self.io.latest_frame() is frame:
                break  # nothing left to undo
        return sent


def _fill(text: str, values: Mapping[str, str]) -> str:
    for key, value in values.items():
        text = text.replace(f"${key}", value)
    return text
