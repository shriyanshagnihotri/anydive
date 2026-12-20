"""Readback before acting (A-7.2): the element under the pointer and the focused field.

The probe reads through C-6 ``ExecutorSession.inspect`` only, so it never changes the target.
It runs in the executor's queue behind the commands already sent, so it sees the screen as the
command will find it. It prefers a ``dom`` readback (roles, labels, ``href``, form context,
``secure`` fields) and falls back to ``accessibility``. Any failure yields empty facts: the
classifier then reports the command as not classified and the risk check may tighten it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from anydive.interfaces import ExecutorSession
from anydive.proto import (
    Command,
    CommandType,
    InspectArgs,
    InspectKind,
    ReadbackBody,
    UINode,
)
from anydive.safety.classify import Element, Facts

__all__ = ["needs_probe", "probe", "to_element"]

log = logging.getLogger(__name__)

_MAX_NODES: Final = 1500
_ROLE_ALIASES: Final[Mapping[str, str]] = {
    "radiobutton": "radio",
    "textfield": "textbox",
    "textarea": "textbox",
    "combobox": "combobox",
    "statictext": "text",
    "sheet": "dialog",
}
_KEY_PROBE: Final = frozenset({"enter", "return", "space", " "})


def needs_probe(command: Command) -> bool:
    """True for commands whose class depends on what is under the pointer or focused."""
    t = command.type
    if t in (CommandType.CLICK, CommandType.DRAG, CommandType.TEXT):
        return True
    if t is CommandType.PRESS:
        keys = {str(k).lower() for k in (command.args or {}).get("keys", [])}
        return bool(keys & _KEY_PROBE)
    return False


async def probe(command: Command, session: ExecutorSession, timeout_s: float = 5.0) -> Facts:
    """Read back what ``command`` would act on. Never raises; empty facts on any failure."""
    try:
        readback = await asyncio.wait_for(_inspect(session), timeout_s)
    except Exception as exc:  # the gate never raises: no facts means "not classified"
        log.info("safety probe failed: %s", type(exc).__name__)
        return Facts()
    nodes = _nodes(readback)
    url = readback.url or ""
    args: Mapping[str, Any] = command.args or {}
    if command.type is CommandType.CLICK:
        pointed: tuple[Element | None, ...] = (_at(nodes, args.get("x"), args.get("y")),)
        return Facts(True, url, pointed, _focused(nodes))
    if command.type is CommandType.DRAG:
        ends = [args.get("from") or {}, args.get("to") or {}]
        pointed = tuple(_at(nodes, p.get("x"), p.get("y")) for p in ends)
        return Facts(True, url, pointed, None)
    return Facts(True, url, (), _focused(nodes))


async def _inspect(session: ExecutorSession) -> ReadbackBody:
    kinds = _kinds(session)
    order = [k for k in (InspectKind.DOM, InspectKind.ACCESSIBILITY) if kinds is None or k in kinds]
    last: Exception | None = None
    for kind in order:
        try:
            return await session.inspect(InspectArgs(kind=kind, max_nodes=_MAX_NODES))
        except Exception as exc:
            last = exc
    raise last or LookupError("the target has no tree readback")


def _kinds(session: ExecutorSession) -> Sequence[InspectKind] | None:
    hello = getattr(session, "hello", None)
    caps = getattr(hello, "capabilities", None)
    kinds = getattr(caps, "inspect_kinds", None)
    return list(kinds) if isinstance(kinds, list) else None


def _nodes(readback: ReadbackBody) -> list[UINode]:
    payload: Any = readback.payload
    raw = payload.get("nodes") if isinstance(payload, Mapping) else getattr(payload, "nodes", None)
    out: list[UINode] = []
    for n in raw or []:
        with contextlib.suppress(ValueError, TypeError):
            out.append(n if isinstance(n, UINode) else UINode.model_validate(n))
    return out


def _role(raw: str) -> str:
    r = raw.strip()
    if r.startswith("AX"):
        r = r[2:]
    r = r.lower()
    return _ROLE_ALIASES.get(r, r)


def to_element(node: UINode, ancestors: Sequence[UINode] = ()) -> Element:
    """A readback node and its ancestors (nearest first) as a classifier :class:`Element`."""
    chain = tuple(to_element(a) for a in ancestors)
    role = _role(node.role)
    states = frozenset(s.lower() for s in node.states or ())
    if role == "securetextfield":
        states |= {"secure"}
    return Element(
        role=role,
        name=node.name or "",
        value=node.value or "",
        states=states,
        attributes=dict(node.attributes or {}),
        ancestors=chain,
    )


def _contains(node: UINode, x: float, y: float) -> bool:
    b = node.bounds
    return b is not None and b.x <= x < b.x + b.width and b.y <= y < b.y + b.height


def _at(nodes: Sequence[UINode], x: Any, y: Any) -> Element | None:
    """The deepest node whose bounds contain (x, y), with its containing ancestors."""
    if not isinstance(x, int | float) or not isinstance(y, int | float):
        return None
    best: tuple[UINode, list[UINode]] | None = None

    def walk(level: Sequence[UINode], path: list[UINode]) -> None:
        nonlocal best
        # later siblings paint on top: search them first, keep the first deepest hit
        for node in reversed(level):
            inside = _contains(node, x, y)
            if inside and (best is None or len(path) + 1 > len(best[1]) + 1):
                best = (node, list(path))
            walk(node.children or [], [*path, node] if inside else path)

    walk(nodes, [])
    if best is None:
        return None
    node, path = best
    return to_element(node, list(reversed(path)))


def _focused(nodes: Sequence[UINode]) -> Element | None:
    def walk(level: Sequence[UINode], path: list[UINode]) -> Element | None:
        for node in level:
            if "focused" in {s.lower() for s in node.states or ()}:
                return to_element(node, list(reversed(path)))
            hit = walk(node.children or [], [*path, node])
            if hit is not None:
                return hit
        return None

    return walk(nodes, [])
