"""Helpers over readback payloads shared by the screen oracles (A-8.3)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from anydive.proto import UINode

__all__ = [
    "ELLIPSIS",
    "SECURE",
    "is_secure",
    "node_text",
    "norm",
    "norm_role",
    "walk",
]

#: Readback strings cut by the executor end with this character (ADR-0011).
ELLIPSIS = "…"
#: The state a target puts on a field whose value must never be read (C-7, ADR-0006, ADR-0011).
SECURE = "secure"


def norm(text: str) -> str:
    """Collapse whitespace and casefold, so line breaks and case do not decide a verdict."""
    return " ".join(text.split()).casefold()


def norm_role(role: str) -> str:
    """``AXButton`` (macOS) and ``button`` (browser) compare equal."""
    r = role.strip()
    if r.startswith("AX") and len(r) > 2 and r[2].isupper():
        r = r[2:]
    return r.casefold()


def walk(nodes: Iterable[UINode]) -> Iterator[UINode]:
    """Every node, depth first, parents before children."""
    for n in nodes:
        yield n
        yield from walk(n.children or ())


def is_secure(node: UINode) -> bool:
    """True when the target marked the node as a secure field."""
    return SECURE in (node.states or ())


def node_text(node: UINode) -> str:
    """The node's own text: its name, else its descendants' names joined.

    The browser's ``dom`` readback names a text-bearing element by its content (ADR-0011); a
    container without a name of its own is read through its children.
    """
    if node.name:
        return node.name
    parts = [n.name for n in walk(node.children or ()) if n.name]
    return " ".join(parts)
