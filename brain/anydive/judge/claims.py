"""Plain-language claims for C-10 assertions, and readback text a judge can read (A-6.4).

A judge sees what the screen shows and what the executor read back, never the planner's own
account (D-10). These helpers turn an assertion into one checkable sentence and a readback into
bounded text.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

from anydive.interfaces import Assertion
from anydive.proto import ReadbackBody

__all__ = ["MAX_READBACK_CHARS", "claim_text", "readback_text"]

#: Characters of readback text passed to a judge; the rest is cut.
MAX_READBACK_CHARS: Final = 4000


def claim_text(assertion: Assertion) -> str:
    """One sentence that is true exactly when the assertion holds."""
    p = assertion.params
    if assertion.kind == "text_visible":
        return f"The text {p.get('text')!r} is visible on the screen."
    if assertion.kind == "url_is":
        return (
            f"The browser page currently open is {p.get('url')!r}. The address bar is not in the "
            "screenshot, so judge only from what the page itself shows."
        )
    if assertion.kind == "element_state":
        target = p.get("selector") or " ".join(
            str(p[k]) for k in ("role", "name") if p.get(k) is not None
        )
        return f"The element {target!r} is in the state {_compact(p.get('state'))}."
    if assertion.kind == "http_json":
        return (
            f"The application's saved state has {p.get('pointer')!r} equal to "
            f"{_compact(p.get('equals'))}."
        )
    if assertion.kind == "file_exists":
        extra = f" and contains {p.get('contains')!r}" if p.get("contains") else ""
        return f"The file {p.get('path')!r} exists{extra}."
    return f"The check {assertion.kind} holds with {_compact(dict(p))}."


def readback_text(readbacks: Sequence[ReadbackBody], limit: int = MAX_READBACK_CHARS) -> str:
    """Readbacks as text, newest first, cut to ``limit`` characters."""
    parts: list[str] = []
    for rb in reversed(readbacks):
        payload: Mapping[str, Any] = rb.payload
        body = payload.get("text") if isinstance(payload.get("text"), str) else None
        parts.append(f"[{rb.kind} readback]\n{body if body is not None else _compact(payload)}")
    text = "\n\n".join(parts)
    return text if len(text) <= limit else text[:limit] + " ..."


def _compact(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(value)
