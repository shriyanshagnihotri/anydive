"""The app capability card (A-6.11, ADR-0021): what explore proved about a drawing UI.

A card holds small macros, one per drawing tool and one per style. A macro is a list of
:class:`Step`; a step presses keys, clicks a control by its accessible role and name (found by
readback when it runs, never by a remembered position), types text, waits, or performs the
element's own gesture (``draw``). ``$hex`` in typed text is the colour as six hex digits and
``$text`` the element's text.

Only macros that explore saw work are ``verified``; the scene composer may use nothing else.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

__all__ = [
    "GESTURES",
    "OPS",
    "TOOL_KINDS",
    "Box",
    "Card",
    "Step",
    "ToolMacro",
    "parse_box",
    "parse_steps",
]

#: Tool kinds the composer can ask for.
TOOL_KINDS: Final = ("polyline", "freehand", "rectangle", "ellipse", "text")
#: How a tool draws an element: click each point, drag corner to corner, drag along the
#: points with the button held (RFC 0009 path), or click then type.
GESTURES: Final = ("points", "drag", "path", "click")
OPS: Final = ("press", "click", "set", "type", "wait", "draw")
MAX_STEPS: Final = 12

type Box = tuple[int, int, int, int]
"""x0, y0, x1, y1 in frame pixels."""


@dataclass(frozen=True, slots=True)
class Step:
    """One macro step."""

    op: str
    keys: tuple[str, ...] = ()
    role: str = ""
    name: str = ""
    text: str = ""
    ms: int = 0

    def describe(self) -> str:
        if self.op == "press":
            return "press " + "+".join(self.keys)
        if self.op == "click":
            return f"click {self.role} {self.name!r}".replace("  ", " ")
        if self.op == "set":
            return f"set {self.role} {self.name!r} to {self.text!r}".replace("  ", " ")
        if self.op == "type":
            return f"type {self.text!r}"
        if self.op == "wait":
            return f"wait {self.ms}ms"
        return "draw"

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"op": self.op}
        if self.keys:
            out["keys"] = list(self.keys)
        if self.role:
            out["role"] = self.role
        if self.name:
            out["name"] = self.name
        if self.text:
            out["text"] = self.text
        if self.ms:
            out["ms"] = self.ms
        return out


@dataclass(frozen=True, slots=True)
class ToolMacro:
    """How to draw one kind of element."""

    kind: str
    activate: tuple[Step, ...]
    gesture: str
    finish: tuple[Step, ...] = ()
    verified: bool = False
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "activate": [s.to_json() for s in self.activate],
            "gesture": self.gesture,
            "finish": [s.to_json() for s in self.finish],
            "verified": self.verified,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class Card:
    """What explore learned about one app."""

    app: str
    canvas: Box
    scratch: Box
    tools: Mapping[str, ToolMacro] = field(default_factory=dict)
    #: Style macros by name: ``stroke`` and ``fill`` take ``$hex``; others are options.
    styles: Mapping[str, tuple[Step, ...]] = field(default_factory=dict)
    verified_styles: frozenset[str] = frozenset()
    undo: tuple[Step, ...] = ()
    #: Back to a neutral state: no tool in use, nothing selected.
    reset: tuple[Step, ...] = (Step("press", keys=("Escape",)),)
    notes: tuple[str, ...] = ()

    def usable_tools(self) -> list[str]:
        return [k for k in TOOL_KINDS if k in self.tools and self.tools[k].verified]

    def usable_options(self) -> list[str]:
        return sorted(n for n in self.verified_styles if n not in ("stroke", "fill"))

    def with_tools(self, tools: Mapping[str, ToolMacro]) -> Card:
        return replace(self, tools=dict(tools))

    def summary(self) -> str:
        """The proven abilities, for the composer: nothing unverified is listed."""
        lines = [
            f"Drawing area (frame pixels): x {self.canvas[0]}..{self.canvas[2]}, "
            f"y {self.canvas[1]}..{self.canvas[3]}."
        ]
        for kind in self.usable_tools():
            tool = self.tools[kind]
            how = {
                "points": "click each point; straight segments between points",
                "path": "one stroke through all the points, button held (freehand)",
                "drag": "two points: opposite corners of the bounding box",
                "click": "one point (top-left of the text) and the text",
            }[tool.gesture]
            lines.append(f"- tool {kind}: {how}." + (f" {tool.note}" if tool.note else ""))
        colours = [n for n in ("stroke", "fill") if n in self.verified_styles]
        if colours:
            lines.append("- any hex colour for: " + ", ".join(colours) + ".")
        options = self.usable_options()
        if options:
            lines.append("- options: " + ", ".join(options) + ".")
        lines.extend(f"- note: {n}" for n in self.notes)
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "canvas": list(self.canvas),
            "scratch": list(self.scratch),
            "tools": {k: t.to_json() for k, t in self.tools.items()},
            "styles": {k: [s.to_json() for s in v] for k, v in self.styles.items()},
            "verified_styles": sorted(self.verified_styles),
            "undo": [s.to_json() for s in self.undo],
            "reset": [s.to_json() for s in self.reset],
            "notes": list(self.notes),
        }

    def dumps(self) -> str:
        return json.dumps(self.to_json(), sort_keys=True)


def parse_steps(raw: Any, *, allow_draw: bool = False) -> tuple[Step, ...]:
    """Valid steps from a model's macro; anything malformed is dropped. A macro longer than
    ``MAX_STEPS`` is cut."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return ()
    out: list[Step] = []
    for item in raw if isinstance(raw, Sequence) and not isinstance(raw, str) else ():
        step = _step(item, allow_draw)
        if step is not None:
            out.append(step)
    return tuple(out[:MAX_STEPS])


def _step(item: Any, allow_draw: bool) -> Step | None:
    if not isinstance(item, Mapping):
        return None
    op = item.get("op")
    if op == "press":
        keys = item.get("keys")
        if isinstance(keys, str):
            keys = [keys]
        if isinstance(keys, Sequence) and keys and all(isinstance(k, str) and k for k in keys):
            return Step("press", keys=tuple(keys))
    elif op == "click":
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            return Step("click", role=str(item.get("role") or ""), name=name.strip())
    elif op == "set":
        name, text = item.get("name"), item.get("text")
        if isinstance(name, str) and name.strip() and isinstance(text, str) and text:
            return Step("set", role=str(item.get("role") or ""), name=name.strip(), text=text)
    elif op == "type":
        text = item.get("text")
        if isinstance(text, str) and text:
            return Step("type", text=text)
    elif op == "wait":
        ms = item.get("ms")
        if isinstance(ms, int | float) and 0 < ms <= 2000:
            return Step("wait", ms=int(ms))
    elif op == "draw" and allow_draw:
        return Step("draw")
    return None


def parse_box(raw: Any, within: Box) -> Box | None:
    """A box clamped to ``within``, or None when it is malformed or too small."""
    if not isinstance(raw, Sequence) or isinstance(raw, str) or len(raw) != 4:
        return None
    try:
        x0, y0, x1, y1 = (int(v) for v in raw)
    except (TypeError, ValueError):
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    x0, y0 = max(x0, within[0]), max(y0, within[1])
    x1, y1 = min(x1, within[2]), min(y1, within[3])
    if x1 - x0 < 40 or y1 - y0 < 40:
        return None
    return x0, y0, x1, y1
