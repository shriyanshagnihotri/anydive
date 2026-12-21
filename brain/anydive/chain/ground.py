"""Find a named step's control in a DOM or accessibility readback (A-6.8).

A readback filtered by ``name`` returns every visible node whose accessible name contains the
label. :func:`pick` ranks them: the exact label beats a longer name that contains it, a
control of the step's kind beats text, and ``near`` picks, among equals, the one closest to the
node that shows that text. A tie that ``near`` does not break is ``ambiguous``: the runner
never guesses between two controls.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from anydive.chain.steps import Step

__all__ = ["Candidate", "Pick", "flatten", "hit_names", "pick"]

_CLICKABLE: Final = frozenset(
    {
        "button",
        "link",
        "checkbox",
        "radio",
        "tab",
        "option",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "switch",
        "combobox",
        "listitem",
        "cell",
        "row",
        "summary",
        "img",
    }
)
_FIELDS: Final = frozenset({"textbox", "searchbox", "combobox", "spinbutton", "listbox"})
#: macOS accessibility roles, as the ranking's role names.
_AX_ROLES: Final = {
    "AXButton": "button",
    "AXMenuButton": "button",
    "AXPopUpButton": "combobox",
    "AXComboBox": "combobox",
    "AXTextField": "textbox",
    "AXTextArea": "textbox",
    "AXSecureTextField": "textbox",
    "AXSearchField": "searchbox",
    "AXCheckBox": "checkbox",
    "AXRadioButton": "radio",
    "AXLink": "link",
    "AXMenuItem": "menuitem",
    "AXMenuBarItem": "menuitem",
    "AXTab": "tab",
    "AXCell": "cell",
    "AXRow": "row",
    "AXImage": "img",
    "AXStaticText": "text",
    "AXIncrementor": "spinbutton",
}


@dataclass(frozen=True, slots=True)
class Candidate:
    role: str
    name: str
    x: int
    y: int
    width: int
    height: int
    value: str | None = None
    states: tuple[str, ...] = ()

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2

    def contains(self, point: tuple[int, int]) -> bool:
        px, py = point
        return self.x <= px < self.x + self.width and self.y <= py < self.y + self.height


@dataclass(frozen=True, slots=True)
class Pick:
    """The chosen control, or why there is none (``not_found``, ``ambiguous``)."""

    candidate: Candidate | None
    reason: str = ""
    others: tuple[Candidate, ...] = ()


def flatten(nodes: Sequence[Mapping[str, Any]]) -> Iterator[Candidate]:
    """Every node with bounds, depth first."""
    for node in nodes:
        bounds = node.get("bounds") or {}
        if bounds.get("width", 0) > 0 and bounds.get("height", 0) > 0:
            role = str(node.get("role") or "")
            yield Candidate(
                role=_AX_ROLES.get(role, role),
                name=str(node.get("name") or ""),
                x=int(bounds["x"]),
                y=int(bounds["y"]),
                width=int(bounds["width"]),
                height=int(bounds["height"]),
                value=node.get("value"),
                states=tuple(node.get("states") or ()),
            )
        yield from flatten(node.get("children") or ())


def _norm(s: str) -> str:
    return " ".join(s.lower().split()).strip(" :*")


def _score(c: Candidate, step: Step) -> int:
    label, name = _norm(step.target), _norm(c.name)
    if label not in name:
        return -1
    score = 4 if name == label else 0
    role = c.role.lower()
    if step.role and role == step.role.lower():
        score += 3
    if step.action == "type":
        score += 4 if role in _FIELDS else -4
    elif role in _CLICKABLE:
        score += 2
    elif role == "label":
        score += 1
    if "disabled" in c.states:
        score -= 6
    return score


def pick(
    nodes: Sequence[Mapping[str, Any]],
    step: Step,
    near: Sequence[Mapping[str, Any]] = (),
) -> Pick:
    """The control ``step`` names among ``nodes`` (a readback filtered by its label)."""
    scored = [(s, c) for c in _unique(flatten(nodes)) if (s := _score(c, step)) >= 0]
    if not scored:
        return Pick(None, "not_found")
    best = max(s for s, _ in scored)
    top = [c for s, c in scored if s == best]
    top = _innermost(top)
    if len(top) == 1:
        return Pick(top[0])
    anchors = [a for a in flatten(near) if step.near and _norm(step.near) in _norm(a.name)]
    if anchors:
        ranked = sorted(top, key=lambda c: min(_distance(c, a) for a in anchors))
        first, second = ranked[0], ranked[1]
        d1 = min(_distance(first, a) for a in anchors)
        d2 = min(_distance(second, a) for a in anchors)
        if d1 < d2:
            return Pick(first, others=tuple(ranked[1:]))
    return Pick(None, "ambiguous", tuple(top))


def hit_names(nodes: Sequence[Mapping[str, Any]], point: tuple[int, int]) -> list[str]:
    """Names of the nodes under ``point`` (from a readback of a small region around it)."""
    return [c.name for c in flatten(nodes) if c.name and c.contains(point)]


def label_matches(names: Sequence[str], label: str) -> bool:
    """Whether any of ``names`` contains ``label`` (case and spacing ignored)."""
    want = _norm(label)
    return any(want in _norm(n) for n in names)


def _unique(cands: Iterator[Candidate]) -> list[Candidate]:
    seen: set[tuple[int, int, int, int, str]] = set()
    out = []
    for c in cands:
        key = (c.x, c.y, c.width, c.height, c.role)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def _innermost(cands: list[Candidate]) -> list[Candidate]:
    """Drop candidates that contain another candidate (a list item around its link)."""
    out = []
    for c in cands:
        inner = any(
            o is not c
            and o.x >= c.x
            and o.y >= c.y
            and o.x + o.width <= c.x + c.width
            and o.y + o.height <= c.y + c.height
            and (o.width, o.height) != (c.width, c.height)
            for o in cands
        )
        if not inner:
            out.append(c)
    # Same box, different roles (a label wrapping its input): keep one.
    seen: set[tuple[int, int, int, int]] = set()
    unique = []
    for c in out:
        key = (c.x, c.y, c.width, c.height)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def _distance(a: Candidate, b: Candidate) -> float:
    (ax, ay), (bx, by) = a.center, b.center
    return float(((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5)
