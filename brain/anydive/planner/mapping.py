"""Map Claude tool calls to C-2 commands (A-5.3).

The planner offers Claude the ``computer_toolset_20260801`` toolset plus three user-defined tools
(``inspect``, ``launch``, ``finish``; see :mod:`anydive.planner.tools`). Each call becomes zero
or more C-2 commands, or a local answer the brain gives without the executor:

| Call | C-2 commands |
| --- | --- |
| ``left_click``, ``right_click``, ``middle_click``, ``double_click``, ``triple_click`` | click |
| ``left_click_drag`` | ``drag`` (modifiers: ``hold`` ... ``release``) |
| ``draw_path`` | ``drag`` with ``path`` (RFC 0009) |
| ``mouse_move`` | ``move`` |
| ``scroll`` | ``scroll`` (modifiers: ``hold`` ... ``release``) |
| ``type`` | ``text`` |
| ``key`` | ``press``, ``repeat`` times |
| ``hold_key`` | ``hold`` each key, ``wait``, ``release`` in reverse |
| ``wait`` | ``wait`` in pieces of at most 10 s |
| ``zoom`` | ``inspect`` kind ``still`` of the region |
| ``inspect`` / ``launch`` / ``finish`` | ``inspect`` / ``launch`` / ``stop`` |
| ``screenshot``, ``cursor_position`` | none: answered from the newest frame and cursor |

Coordinates from Claude are pixels of the screenshot it was shown, which is the executor frame
itself (frames are sent unscaled), so they pass through unchanged as frame pixels (D-7).
Key names are xdotool style in the toolset and W3C UI Events ``key`` values in C-2.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from anydive.proto import (
    Command,
    CommandState,
    CommandType,
    InspectKind,
    MouseButton,
)

__all__ = [
    "COMPUTER_TOOLSET",
    "LOCAL_CALLS",
    "SCROLL_PX_PER_CLICK",
    "CallPlan",
    "MapContext",
    "first_command_type",
    "key_error",
    "map_call",
    "to_w3c_key",
    "to_w3c_keys",
]

COMPUTER_TOOLSET: Final = "computer"
#: Frame pixels per scroll-wheel click of the toolset's ``scroll_amount``.
SCROLL_PX_PER_CLICK: Final = 100
#: Longest single C-2 ``wait``.
MAX_WAIT_MS: Final = 10_000
#: Calls answered by the brain, without a command.
LOCAL_CALLS: Final = frozenset({"screenshot", "cursor_position"})

_CLICKS: Final[Mapping[str, tuple[MouseButton, int]]] = {
    "left_click": (MouseButton.LEFT, 1),
    "right_click": (MouseButton.RIGHT, 1),
    "middle_click": (MouseButton.MIDDLE, 1),
    "double_click": (MouseButton.LEFT, 2),
    "triple_click": (MouseButton.LEFT, 3),
}
_FIRST_TYPE: Final[Mapping[str, CommandType]] = {
    **{name: CommandType.CLICK for name in _CLICKS},
    "mouse_move": CommandType.MOVE,
    "type": CommandType.TEXT,
    "key": CommandType.PRESS,
    "wait": CommandType.WAIT,
    "zoom": CommandType.INSPECT,
    "launch": CommandType.LAUNCH,
    "finish": CommandType.STOP,
}

_KEYS: Final[Mapping[str, str]] = {
    "return": "Enter",
    "enter": "Enter",
    "kp_enter": "Enter",
    "tab": "Tab",
    "escape": "Escape",
    "esc": "Escape",
    "backspace": "Backspace",
    "delete": "Delete",
    "del": "Delete",
    "space": " ",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "page_up": "PageUp",
    "prior": "PageUp",
    "pageup": "PageUp",
    "page_down": "PageDown",
    "next": "PageDown",
    "pagedown": "PageDown",
    "home": "Home",
    "end": "End",
    "insert": "Insert",
    "caps_lock": "CapsLock",
    "super": "cmd",
    "super_l": "cmd",
    "super_r": "cmd",
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "win": "cmd",
    "ctrl": "ctrl",
    "control": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "alt": "alt",
    "option": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "shift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "minus": "-",
    "plus": "+",
    "equal": "=",
    "comma": ",",
    "period": ".",
    "slash": "/",
}
_MODIFIERS: Final = frozenset({"cmd", "ctrl", "alt", "shift"})


#: W3C named keys the executors press (C-1 ``KeyName``; the browser target's key table).
_NAMED: Final = frozenset(
    {
        "Enter", "Tab", "Escape", "Backspace", "Delete", " ", "ArrowUp", "ArrowDown",
        "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End", "Insert", "CapsLock",
        "Meta", "Control", "Alt", "Shift",
    }
)  # fmt: skip
_MAX_KEY: Final = 32  # C-1 KeyName maxLength


def key_error(keys: Sequence[str]) -> str | None:
    """Why ``keys`` (C-2 ``press`` names) cannot be sent, or None when every one is a C-1 key:
    one character, a modifier, a W3C named key or F1-F24. A model sometimes writes tool-call
    markup or a phrase where a key belongs; the executor would reject the whole message."""
    if not keys:
        return "no key given"
    for key in keys:
        if len(key) > _MAX_KEY or (len(key) > 1 and not key.strip()):
            return f"{key[:40]!r} is not a key name"
        if len(key) == 1 or key in _MODIFIERS or key in _NAMED:
            continue
        if key[0] == "F" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
            continue
        return (
            f"{key[:40]!r} is not a key name; use one character, a modifier (cmd, ctrl, alt, "
            "shift), Enter, Tab, Escape, Backspace, Delete, space, arrows, PageUp, PageDown, "
            "Home, End or F1-F24, joined with +"
        )
    return None


def _checked(keys: list[str]) -> list[str]:
    error = key_error(keys)
    if error:
        raise _BadInput(error)
    return keys


def to_w3c_key(name: str) -> str:
    """One xdotool-style key name as a W3C ``key`` value (C-2)."""
    stripped = name.strip()
    lowered = stripped.lower()
    if lowered in _KEYS:
        return _KEYS[lowered]
    if len(lowered) > 1 and lowered[0] == "f" and lowered[1:].isdigit():
        return "F" + lowered[1:]
    return stripped


def to_w3c_keys(combo: str) -> list[str]:
    """A ``+``-joined combination as a C-2 ``press`` key list, modifiers first."""
    if combo.strip() == "+":
        return ["+"]
    keys = [to_w3c_key(part) for part in combo.split("+") if part.strip()]
    if any(k in _MODIFIERS for k in keys):
        keys = [k.lower() if len(k) == 1 else k for k in keys]
    return keys


@dataclass(slots=True)
class MapContext:
    """What mapping needs to know about the turn. ``cursor`` is updated by pointer commands."""

    batch: str
    revision: int
    frame_id: str | None
    frame_size: tuple[int, int]
    new_id: Callable[[], str]
    cursor: tuple[int, int] = (0, 0)


@dataclass(frozen=True, slots=True)
class CallPlan:
    """The outcome of mapping one tool call."""

    call_id: str
    name: str
    toolset: str | None
    commands: tuple[Command, ...] = ()
    local: str | None = None
    error: str | None = None
    summary: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)


class _BadInput(ValueError):
    pass


def first_command_type(name: str) -> CommandType | None:
    """The type of the first command a call maps to, when it is known from the name alone.

    Used to announce a command as soon as a tool call starts streaming.
    """
    return _FIRST_TYPE.get(name)


def announces_frame(name: str) -> bool:
    """Whether the first command of ``name`` carries ``based_on_frame``.

    An announced command must match its ready form in every field but args and state, so only
    calls whose first command is fixed by the name are announced (custom ``inspect``, drags and
    scrolls are not: their first command depends on the input).
    """
    first = _FIRST_TYPE.get(name)
    return first in _POINTER or name == "zoom"


def map_call(
    call_id: str,
    name: str,
    tool_input: Mapping[str, Any],
    ctx: MapContext,
    *,
    toolset: str | None,
    first_id: str | None = None,
) -> CallPlan:
    """Map one complete tool call. Invalid input gives a plan with ``error`` and no commands.

    ``first_id`` reuses an id already announced for this call as the first command's id.
    """
    ids = _Ids(ctx.new_id, first_id)
    try:
        if name in LOCAL_CALLS:
            return CallPlan(call_id, name, toolset, local=name, summary=name)
        builder = _BUILDERS.get(name)
        if builder is None:
            raise _BadInput(f"{name} is not available in this environment")
        specs, summary = builder(tool_input, ctx)
    except (_BadInput, TypeError, ValueError, KeyError) as exc:
        return CallPlan(call_id, name, toolset, error=f"invalid {name} call: {exc}")
    commands = tuple(_command(ids.next(), ctype, args, ctx) for ctype, args in specs)
    return CallPlan(call_id, name, toolset, commands=commands, summary=summary)


class _Ids:
    def __init__(self, new_id: Callable[[], str], first: str | None) -> None:
        self._new, self._first = new_id, first

    def next(self) -> str:
        if self._first is not None:
            first, self._first = self._first, None
            return first
        return self._new()


_POINTER: Final = frozenset({CommandType.MOVE, CommandType.CLICK, CommandType.DRAG})


def _command(cid: str, ctype: CommandType, args: dict[str, Any], ctx: MapContext) -> Command:
    needs_frame = ctype in _POINTER or ctype is CommandType.SCROLL
    needs_frame = needs_frame or (ctype is CommandType.INSPECT and "region" in args)
    return Command(
        id=cid,
        batch=ctx.batch,
        revision=ctx.revision,
        based_on_frame=ctx.frame_id if needs_frame else None,
        state=CommandState.READY,
        type=ctype,
        args=args,
    )


# --- builders ---------------------------------------------------------------------------------

Spec = tuple[CommandType, dict[str, Any]]
Builder = Callable[[Mapping[str, Any], MapContext], tuple[list[Spec], str]]


def _point(value: Any, ctx: MapContext, field_name: str = "coordinate") -> tuple[int, int]:
    if value is None:
        return ctx.cursor
    if not isinstance(value, Sequence) or len(value) != 2:
        raise _BadInput(f"{field_name} must be [x, y]")
    x, y = (round(float(v)) for v in value)
    return int(x), int(y)


def _region(value: Any, ctx: MapContext) -> dict[str, int]:
    if not isinstance(value, Sequence) or len(value) != 4:
        raise _BadInput("region must be [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (round(float(v)) for v in value)
    w, h = ctx.frame_size
    x0, x1 = sorted((max(0, min(x0, w)), max(0, min(x1, w))))
    y0, y1 = sorted((max(0, min(y0, h)), max(0, min(y1, h))))
    if x1 - x0 < 1 or y1 - y0 < 1:
        raise _BadInput("region is empty")
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _modifier_keys(text: Any) -> list[str]:
    if not text:
        return []
    keys = _checked(to_w3c_keys(str(text)))
    bad = [k for k in keys if k not in _MODIFIERS]
    if bad:
        raise _BadInput(f"modifiers must be shift, ctrl, alt or super, got {bad}")
    return keys


def _wrap_held(keys: list[str], inner: list[Spec]) -> list[Spec]:
    held = [(CommandType.HOLD, {"key": k}) for k in keys]
    released = [(CommandType.RELEASE, {"key": k}) for k in reversed(keys)]
    return [*held, *inner, *released]


def _waits(ms: int) -> list[Spec]:
    if ms < 0:
        raise _BadInput("duration must not be negative")
    pieces = max(1, math.ceil(ms / MAX_WAIT_MS))
    return [
        (CommandType.WAIT, {"ms": min(MAX_WAIT_MS, ms - i * MAX_WAIT_MS)}) for i in range(pieces)
    ]


def _click(name: str) -> Builder:
    button, count = _CLICKS[name]

    def build(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
        x, y = _point(inp.get("coordinate"), ctx)
        args: dict[str, Any] = {"x": x, "y": y, "button": str(button), "count": count}
        mods = _modifier_keys(inp.get("text"))
        if mods:
            args["modifiers"] = mods
        ctx.cursor = (x, y)
        return [(CommandType.CLICK, args)], f"{name} ({x},{y})"

    return build


def _drag(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    start = _point(inp.get("start_coordinate"), ctx, "start_coordinate")
    end = _point(inp["coordinate"], ctx)
    ctx.cursor = end
    drag = (
        CommandType.DRAG,
        {"from": {"x": start[0], "y": start[1]}, "to": {"x": end[0], "y": end[1]}},
    )
    return _wrap_held(_modifier_keys(inp.get("text")), [drag]), f"drag {start}->{end}"


def _draw_path(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    raw = inp["points"]
    if not isinstance(raw, Sequence) or isinstance(raw, str) or not 2 <= len(raw) <= 502:
        raise _BadInput("points must be a list of 2 to 502 [x, y] points")
    pts = [_point(p, ctx, f"points[{i}]") for i, p in enumerate(raw)]
    args: dict[str, Any] = {
        "from": {"x": pts[0][0], "y": pts[0][1]},
        "to": {"x": pts[-1][0], "y": pts[-1][1]},
    }
    if len(pts) > 2:
        args["path"] = [{"x": x, "y": y} for x, y in pts[1:-1]]
    if inp.get("duration_ms") is not None:
        args["duration_ms"] = max(0, min(5000, int(inp["duration_ms"])))
    easing = inp.get("easing")
    if easing is not None:
        if easing not in ("linear", "ease_in_out"):
            raise _BadInput("easing must be linear or ease_in_out")
        args["easing"] = str(easing)
    ctx.cursor = pts[-1]
    return [(CommandType.DRAG, args)], f"draw path of {len(pts)} points {pts[0]}->{pts[-1]}"


def _move(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    x, y = _point(inp["coordinate"], ctx)
    ctx.cursor = (x, y)
    return [(CommandType.MOVE, {"x": x, "y": y})], f"move ({x},{y})"


def _scroll(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    x, y = _point(inp.get("coordinate"), ctx)
    direction = str(inp["scroll_direction"])
    amount = int(inp.get("scroll_amount", 3))
    vectors = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
    if direction not in vectors:
        raise _BadInput(f"unknown scroll_direction {direction!r}")
    vx, vy = vectors[direction]
    dist = amount * SCROLL_PX_PER_CLICK
    ctx.cursor = (x, y)
    spec = (CommandType.SCROLL, {"x": x, "y": y, "dx": vx * dist, "dy": vy * dist})
    mods = _modifier_keys(inp.get("text"))
    return _wrap_held(mods, [spec]), f"scroll {direction} {amount} at ({x},{y})"


def _type(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    text = str(inp["text"])
    if not text:
        raise _BadInput("text is empty")
    return [(CommandType.TEXT, {"text": text})], f"type {len(text)} chars"


def _key(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    keys = _checked(to_w3c_keys(str(inp["text"])))
    repeat = int(inp.get("repeat", 1))
    if not 1 <= repeat <= 100:
        raise _BadInput("repeat must be 1 to 100")
    return [(CommandType.PRESS, {"keys": keys})] * repeat, f"key {'+'.join(keys)} x{repeat}"


def _hold_key(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    keys = _checked(to_w3c_keys(str(inp["text"])))
    seconds = float(inp["duration"])
    waits = _waits(int(seconds * 1000))
    return _wrap_held(keys, waits), f"hold {'+'.join(keys)} {seconds}s"


def _wait(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    seconds = float(inp["duration"])
    return _waits(int(seconds * 1000)), f"wait {seconds}s"


def _zoom(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    region = _region(inp["region"], ctx)
    return [(CommandType.INSPECT, {"kind": str(InspectKind.STILL), "region": region})], "zoom"


def _inspect(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    kind = InspectKind(str(inp.get("kind", "text")))
    args: dict[str, Any] = {"kind": str(kind)}
    if inp.get("region") is not None:
        args["region"] = _region(inp["region"], ctx)
    query = inp.get("query")
    if isinstance(query, Mapping):
        clean = {k: str(v) for k, v in query.items() if k in ("role", "name", "text", "selector")}
        if clean:
            args["query"] = clean
    if inp.get("max_nodes") is not None:
        args["max_nodes"] = max(1, min(2000, int(inp["max_nodes"])))
    return [(CommandType.INSPECT, args)], f"inspect {kind}"


def _launch(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    app, url = inp.get("app"), inp.get("url")
    if bool(app) == bool(url):
        raise _BadInput("give exactly one of app or url")
    args = {"app": str(app)} if app else {"url": str(url)}
    return [(CommandType.LAUNCH, args)], f"launch {app or url}"


def _finish(inp: Mapping[str, Any], ctx: MapContext) -> tuple[list[Spec], str]:
    outcome = str(inp["outcome"])
    if outcome not in ("done", "impossible"):
        raise _BadInput("outcome must be done or impossible")
    reason = str(inp.get("reason", ""))[:500] or outcome
    return [(CommandType.STOP, {"outcome": outcome, "reason": reason})], f"finish {outcome}"


_BUILDERS: Final[Mapping[str, Builder]] = {
    **{name: _click(name) for name in _CLICKS},
    "left_click_drag": _drag,
    "draw_path": _draw_path,
    "mouse_move": _move,
    "scroll": _scroll,
    "type": _type,
    "key": _key,
    "hold_key": _hold_key,
    "wait": _wait,
    "zoom": _zoom,
    "inspect": _inspect,
    "launch": _launch,
    "finish": _finish,
}
