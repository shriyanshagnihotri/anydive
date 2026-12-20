"""Screen oracles: ``text_visible``, ``element_state`` and ``url_is`` (A-8.3, C-10).

Each reads the live session through ``inspect`` only (C-2: never changes the target). Anything
that cannot be evaluated is ``unknown``, never ``pass`` (D-10). Values of fields a target marks
``secure`` are never read or compared.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from anydive.interfaces import CheckResult, CheckVerdict, ExecutorSession
from anydive.proto import (
    HelloBody,
    InspectArgs,
    InspectKind,
    InspectQuery,
    ReadbackBody,
    TextPayload,
    TreePayload,
    UINode,
)
from anydive.verify.tree import ELLIPSIS, is_secure, node_text, norm, norm_role, walk

__all__ = [
    "Capabilities",
    "check_element_state",
    "check_text_visible",
    "check_url_is",
]

PASS, FAIL, UNKNOWN = CheckVerdict.PASS, CheckVerdict.FAIL, CheckVerdict.UNKNOWN

#: Nodes asked for per tree readback; the browser caps at 2000 (ADR-0011).
TREE_MAX_NODES = 2000
#: Nodes asked for when a selector or name already narrows the readback.
QUERY_MAX_NODES = 200

#: Boolean states each readback reports, so a missing state means "false" only where the target
#: would have reported it (ADR-0006 for macOS, ADR-0011 for the browser).
DOM_STATES = frozenset(
    {"focused", "disabled", "checked", "selected", "required", "readonly", "expanded", "busy"}
    | {"invalid", "secure", "offscreen"}
)
BROWSER_AX_STATES = DOM_STATES | {"modal", "pressed"}
COMMON_AX_STATES = frozenset({"focused", "disabled", "secure", "selected", "checked", "expanded"})


class Capabilities:
    """What the executor said it can read back, from its ``hello`` when the session has one."""

    def __init__(self, session: ExecutorSession) -> None:
        hello = getattr(session, "hello", None)
        self.target: str = hello.target if isinstance(hello, HelloBody) else ""
        self._kinds = (
            frozenset(hello.capabilities.inspect_kinds) if isinstance(hello, HelloBody) else None
        )

    def has(self, kind: InspectKind) -> bool:
        """True when the kind is listed, or when the session did not say (then we try it)."""
        return self._kinds is None or kind in self._kinds

    def state_vocabulary(self, kind: InspectKind) -> frozenset[str]:
        """States whose absence in a node of this readback kind means false."""
        if kind is InspectKind.DOM:
            return DOM_STATES
        if self.target == "browser":
            return BROWSER_AX_STATES
        return COMMON_AX_STATES


def _result(verdict: CheckVerdict, detail: str, rb: ReadbackBody | None = None) -> CheckResult:
    return CheckResult(verdict, detail, f"readback:{rb.id}" if rb is not None else None)


# --- text_visible -----------------------------------------------------------------------------


async def check_text_visible(
    params: Mapping[str, Any], session: ExecutorSession, caps: Capabilities
) -> CheckResult:
    """Pass when the text is on screen (whitespace and case ignored)."""
    text = params.get("text")
    if not isinstance(text, str) or not text.strip():
        return _result(UNKNOWN, "text_visible needs a non-empty text")
    want = norm(text)
    if caps.has(InspectKind.TEXT):
        rb = await session.inspect(InspectArgs(kind=InspectKind.TEXT))
        payload = rb.decode_payload()
        if not isinstance(payload, TextPayload):
            return _result(UNKNOWN, "text readback had no text", rb)
        if want in norm(payload.text):
            return _result(PASS, f"{text!r} is on screen", rb)
        if rb.truncated:
            return _result(UNKNOWN, f"{text!r} not in the truncated text readback", rb)
        return _result(FAIL, f"{text!r} is not on screen", rb)
    if caps.has(InspectKind.ACCESSIBILITY):
        rb = await session.inspect(
            InspectArgs(kind=InspectKind.ACCESSIBILITY, max_nodes=TREE_MAX_NODES)
        )
        nodes = _tree(rb)
        seen = " ".join(
            part
            for n in walk(nodes)
            if "offscreen" not in (n.states or ())
            for part in (n.name, None if is_secure(n) else n.value)
            if part
        )
        if want in norm(seen):
            return _result(PASS, f"{text!r} is in the accessibility tree", rb)
        # Absence from an accessibility tree does not prove absence from the screen.
        return _result(UNKNOWN, f"{text!r} not in the accessibility tree; no text readback", rb)
    return _result(UNKNOWN, f"target {caps.target or '?'} reads back neither text nor a tree")


# --- element_state ----------------------------------------------------------------------------


async def check_element_state(
    params: Mapping[str, Any], session: ExecutorSession, caps: Capabilities
) -> CheckResult:
    """Find one element by ``selector`` (dom) or ``role``/``name`` and compare ``state``.

    State keys: ``text`` and ``value`` (whitespace and case ignored), ``visible``, ``enabled``
    and the boolean states the readback reports (``checked``, ``selected``, ``disabled`` ...).
    """
    state = params.get("state")
    if not isinstance(state, Mapping) or not state:
        return _result(UNKNOWN, "element_state needs a non-empty state")
    selector, role, name = params.get("selector"), params.get("role"), params.get("name")
    if not any(isinstance(v, str) and v for v in (selector, role, name)):
        return _result(UNKNOWN, "element_state needs a selector or a role and name")

    found = await _find(session, caps, selector, role, name)
    if isinstance(found, CheckResult):
        return found
    node, rb = found
    if node is None:
        if rb.truncated:
            return _result(UNKNOWN, "element not in the truncated readback", rb)
        if all(k == "visible" and _bool(v) is False for k, v in state.items()):
            return _result(PASS, "element is not shown", rb)
        return _result(FAIL, "no visible element matches", rb)

    vocab = caps.state_vocabulary(rb.kind)
    verdicts = [_compare(node, str(k), v, vocab) for k, v in state.items()]
    details = "; ".join(d for _, d in verdicts)
    if any(v is FAIL for v, _ in verdicts):
        return _result(FAIL, details, rb)
    if any(v is UNKNOWN for v, _ in verdicts):
        return _result(UNKNOWN, details, rb)
    return _result(PASS, details, rb)


async def _find(
    session: ExecutorSession, caps: Capabilities, selector: Any, role: Any, name: Any
) -> tuple[UINode | None, ReadbackBody] | CheckResult:
    if isinstance(selector, str) and selector:
        if caps.has(InspectKind.DOM):
            rb = await session.inspect(
                InspectArgs(
                    kind=InspectKind.DOM,
                    query=InspectQuery(selector=selector),
                    max_nodes=QUERY_MAX_NODES,
                )
            )
            return _by_selector(_tree(rb), selector), rb
        if not (role or name):
            return _result(UNKNOWN, f"a selector needs dom readback; {caps.target} has none")
    kind = InspectKind.ACCESSIBILITY if caps.has(InspectKind.ACCESSIBILITY) else InspectKind.DOM
    if not caps.has(kind):
        return _result(UNKNOWN, f"target {caps.target} reads back no tree")
    # The role is matched here, not by the executor: macOS roles are AX names (ADR-0006).
    query = InspectQuery(name=name) if isinstance(name, str) and name else None
    rb = await session.inspect(
        InspectArgs(kind=kind, query=query, max_nodes=QUERY_MAX_NODES if query else TREE_MAX_NODES)
    )
    return _by_role_name(_tree(rb), role, name), rb


def _tree(rb: ReadbackBody) -> Sequence[UINode]:
    payload = rb.decode_payload()
    return payload.nodes if isinstance(payload, TreePayload) else ()


def _by_selector(nodes: Sequence[UINode], selector: str) -> UINode | None:
    """The first match the executor returned. For an ``#id`` selector the id is checked here too,
    so a readback that ignored the query cannot pass for the wrong element."""
    if not nodes:
        return None
    sel = selector.strip()
    if sel.startswith("#") and sel[1:].replace("-", "").replace("_", "").isalnum():
        want = sel[1:]
        for n in walk(nodes):
            if (n.attributes or {}).get("id") == want or n.ref == sel:
                return n
        return None
    return nodes[0]


def _by_role_name(nodes: Sequence[UINode], role: Any, name: Any) -> UINode | None:
    want_role = norm_role(role) if isinstance(role, str) and role else None
    want_name = norm(name) if isinstance(name, str) and name else None
    matches = [
        n
        for n in walk(nodes)
        if (want_role is None or norm_role(n.role) == want_role)
        and (want_name is None or (n.name is not None and want_name in norm(n.name)))
    ]
    if want_name is not None:
        exact = [n for n in matches if n.name is not None and norm(n.name) == want_name]
        if exact:
            return exact[0]
    return matches[0] if matches else None


def _bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    return None


def _compare(node: UINode, key: str, want: Any, vocab: frozenset[str]) -> tuple[CheckVerdict, str]:
    states = set(node.states or ())
    if key in ("text", "value"):
        if key == "value" and is_secure(node):
            return UNKNOWN, "value: secure field, never read"
        if not isinstance(want, str | int | float) or isinstance(want, bool):
            return UNKNOWN, f"{key}: expected a string"
        got = node_text(node) if key == "text" else (node.value or "")
        if norm(got) == norm(str(want)):
            return PASS, f"{key} is {got!r}"
        if got.endswith(ELLIPSIS):
            return UNKNOWN, f"{key}: readback cut at {len(got)} characters"
        return FAIL, f"{key} is {got!r}, not {want!r}"
    flag = _bool(want)
    if flag is None:
        return UNKNOWN, f"{key}: expected true or false"
    if key == "visible":
        got_b = "offscreen" not in states
    elif key == "enabled":
        got_b = "disabled" not in states
    elif key in states:
        got_b = True
    elif key in vocab:
        got_b = False
    else:
        return UNKNOWN, f"{key}: not reported by this readback"
    verdict = PASS if got_b == flag else FAIL
    return verdict, f"{key} is {str(got_b).lower()}"


# --- url_is -----------------------------------------------------------------------------------


async def check_url_is(
    params: Mapping[str, Any], session: ExecutorSession, caps: Capabilities
) -> CheckResult:
    """Always unknown in version 0: no readback kind carries the page URL (ADR-0012).

    The browser's ``dom`` walks the body, ``accessibility`` names the root by the page title,
    ``text`` is visible text; macOS and the fake target expose no URL either. The brain's own
    record of what it launched is not evidence (D-10), so this oracle does not guess.
    """
    if not isinstance(params.get("url"), str) or not params["url"]:
        return _result(UNKNOWN, "url_is needs a url")
    return _result(
        UNKNOWN,
        f"no readback on target {caps.target or '?'} exposes the page URL (ADR-0012)",
    )
