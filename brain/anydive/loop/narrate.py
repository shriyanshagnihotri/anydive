"""Step captions for the overlay (A-5 follow-up): what the agent is doing, in a few words.

The loop shows one short label at the top of the screen while it acts: the model's own words
before its tool calls when it wrote some, else a caption derived from the command. Labels are
for the person watching. They never contain typed text: the model's words are scrubbed of any
text the turn types and of anything that looks like a key or token, and derived captions only
give lengths ("Typing 17 characters").
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Final
from urllib.parse import urlsplit

from anydive.proto import Command, CommandType

MAX_LABEL: Final = 90

_KEYS: Final = {
    "cmd": "⌘",
    "command": "⌘",
    "meta": "⌘",
    "ctrl": "⌃",
    "control": "⌃",
    "alt": "⌥",
    "option": "⌥",
    "shift": "⇧",
    "enter": "↩",
    "return": "↩",
    "tab": "⇥",
    "escape": "⎋",
    "esc": "⎋",
    "backspace": "⌫",
    "delete": "⌦",
    "arrowleft": "←",
    "arrowright": "→",
    "arrowup": "↑",
    "arrowdown": "↓",
    "space": "Space",
    " ": "Space",
}
# Long unbroken runs of letters, digits and token punctuation look like keys or tokens.
_TOKEN: Final = re.compile(r"[A-Za-z0-9_\-+/=.]{24,}")
_SECRET_WORDS: Final = re.compile(r"\b(password|passcode|token|secret|api[ _-]?key)\b", re.I)


def _keys(names: Iterable[Any]) -> str:
    out = []
    for name in names:
        text = str(name)
        out.append(_KEYS.get(text.lower(), text.upper() if len(text) == 1 else text[:12]))
    return "".join(out)


def caption_for(command: Command) -> str:
    """A caption derived only from the command, never echoing typed text."""
    args = command.args or {}
    match command.type:
        case CommandType.CLICK:
            count = int(args.get("count") or 1)
            button = str(args.get("button") or "left")
            if count == 2:
                return "Double-clicking"
            if count >= 3:
                return "Triple-clicking"
            return "Right-clicking" if button == "right" else "Clicking"
        case CommandType.MOVE:
            return "Moving the pointer"
        case CommandType.DRAG:
            return "Dragging"
        case CommandType.SCROLL:
            dy, dx = int(args.get("dy") or 0), int(args.get("dx") or 0)
            if abs(dy) >= abs(dx):
                return "Scrolling down" if dy > 0 else "Scrolling up"
            return "Scrolling right" if dx > 0 else "Scrolling left"
        case CommandType.PRESS:
            return "Pressing " + _keys(args.get("keys") or [])
        case CommandType.HOLD:
            return "Holding " + _keys([args.get("key", "")])
        case CommandType.RELEASE:
            return "Releasing " + _keys([args.get("key", "")])
        case CommandType.TEXT:
            # Traced rows keep only the length of typed text (C-7, ADR-0019).
            n = (
                int(args["text_length"])
                if "text_length" in args
                else len(str(args.get("text", "")))
            )
            return f"Typing {n} character{'s' if n != 1 else ''}"
        case CommandType.LAUNCH:
            if args.get("app"):
                return f"Opening {str(args['app'])[:40]}"
            host = urlsplit(str(args.get("url", ""))).hostname
            return f"Opening {host}" if host else "Opening a page"
        case CommandType.WAIT:
            return "Waiting for the screen"
        case CommandType.INSPECT:
            return "Reading the screen"
        case CommandType.STOP:
            return "Finishing"
    return ""


def label_for(note: str, command: Command, typed: Iterable[str] = ()) -> str:
    """The step label: the model's first sentence when safe to show, else the command caption."""
    text = " ".join(note.split())
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0] if text else ""
    for t in typed:
        if t and t.strip():
            first = first.replace(t, "…")
    if first and not _TOKEN.search(first) and not _SECRET_WORDS.search(first):
        return first if len(first) <= MAX_LABEL else first[: MAX_LABEL - 1].rstrip() + "…"
    return caption_for(command)
