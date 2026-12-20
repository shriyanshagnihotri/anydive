"""Desktop mode: run portable scenarios on a real desktop without touching other windows.

Scenario coordinates are written for a bare frame: ``(10, 10)`` is near the top-left corner,
which on a real Mac is the Apple menu. In desktop mode the kit first finds a target window and
then keeps every point and region inside it:

1. :func:`probe_window` opens its own session, launches the target app (``launch {app}``, which
   also brings it to the front) and reads the action window from the result (RFC 0002
   ``window.bounds``, in frame pixels). The operator opens a scratch document in that app first.
2. :func:`to_window` moves every point that lies inside the frame into the window: ``(x, y)``
   becomes ``(bx + x, by + y)``, clamped to the window. Points outside the frame (used for
   ``out_of_bounds``) are left alone.
3. :func:`outside` tells ``no_message`` checks for frames to ignore a frame whose
   ``changed_region`` lies wholly outside the window, such as a menu-bar clock ticking. A frame
   without ``changed_region`` (everything changed) still counts.

A scenario that cannot be made safe this way says why in ``desktop:`` and is skipped.
"""

from __future__ import annotations

import asyncio
from typing import Any

from mockbrain.conn import Connection, Message, ScenarioFailure

DEFAULT_TIMEOUT = 5.0
_POINT_ARGS = ("from", "to")


async def probe_window(url: str, app: str, ready: dict[str, Any]) -> dict[str, int]:
    """Launch ``app`` in a session of its own and return its window bounds in frame pixels."""
    c = Connection(url, "desktop-probe")
    await c.open()
    try:
        await c.next(lambda m: m.get("type") == "hello", DEFAULT_TIMEOUT, "hello")
        await c.send("ready", ready)
        await c.send("instruction", {"revision": 1, "source": "text"})
        await c.next(lambda m: m.get("type") == "frame", DEFAULT_TIMEOUT, "first frame")
        body = {
            "id": "desktop-probe",
            "batch": "desktop-probe",
            "revision": 1,
            "state": "ready",
            "type": "launch",
            "args": {"app": app},
        }
        await c.send("command", body)
        msg = await c.next(lambda m: m.get("type") == "result", DEFAULT_TIMEOUT, "launch result")
    finally:
        await c.close()
    await asyncio.sleep(0.3)  # let the executor end that session before the scenario connects
    result = msg.get("body", {})
    if result.get("status") != "succeeded":
        raise ScenarioFailure(f"desktop mode: launch {app!r} did not succeed: {result}")
    bounds = (result.get("window") or {}).get("bounds")
    if not bounds or bounds.get("width", 0) < 2 or bounds.get("height", 0) < 2:
        raise ScenarioFailure(
            f"desktop mode: no window bounds for {app!r} on the captured display; "
            "open a document in it on that display first"
        )
    return {k: int(bounds[k]) for k in ("x", "y", "width", "height")}


def to_window(command: dict[str, Any], window: dict[str, int], frame: Message | None) -> None:
    """Move the points and the inspect region of ``command`` into ``window``, in place.
    ``frame`` is the latest frame body (its size tells points on the frame from points off it)."""
    args = command.get("args")
    if not isinstance(args, dict):
        return
    size = (int(frame["width"]), int(frame["height"])) if frame else None
    if "x" in args and "y" in args:
        args["x"], args["y"] = _point(args["x"], args["y"], window, size)
    for key in _POINT_ARGS:
        p = args.get(key)
        if isinstance(p, dict) and "x" in p and "y" in p:
            p["x"], p["y"] = _point(p["x"], p["y"], window, size)
    region = args.get("region")
    if command.get("type") == "inspect" and isinstance(region, dict):
        args["region"] = _region(region, window)


def outside(frame: Message, window: dict[str, int]) -> bool:
    """True when the frame changed only outside the window (it says nothing about the scenario)."""
    changed = frame.get("body", {}).get("changed_region")
    if not changed:
        return False
    return not (
        changed["x"] < window["x"] + window["width"]
        and window["x"] < changed["x"] + changed["width"]
        and changed["y"] < window["y"] + window["height"]
        and window["y"] < changed["y"] + changed["height"]
    )


def _point(x: Any, y: Any, window: dict[str, int], size: tuple[int, int] | None) -> tuple[Any, Any]:
    if not isinstance(x, int) or not isinstance(y, int):
        return x, y
    if size is not None and not (0 <= x < size[0] and 0 <= y < size[1]):
        return x, y  # deliberately off the frame (out_of_bounds): keep it there
    return (
        window["x"] + min(max(x, 0), window["width"] - 1),
        window["y"] + min(max(y, 0), window["height"] - 1),
    )


def _region(region: dict[str, Any], window: dict[str, int]) -> dict[str, int]:
    x = window["x"] + min(max(int(region.get("x", 0)), 0), window["width"] - 1)
    y = window["y"] + min(max(int(region.get("y", 0)), 0), window["height"] - 1)
    w = max(1, min(int(region.get("width", window["width"])), window["x"] + window["width"] - x))
    h = max(1, min(int(region.get("height", window["height"])), window["y"] + window["height"] - y))
    return {"x": x, "y": y, "width": w, "height": h}
