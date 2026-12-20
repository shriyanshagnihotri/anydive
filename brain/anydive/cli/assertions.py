"""Parse ``--assert`` values into C-10 assertions.

``KIND:JSON`` gives the parameters as a JSON object, for any kind::

    --assert 'element_state:{"selector": "#summary-plan", "state": {"text": "Pro"}}'

``KIND:VALUE`` is a shorthand for the kinds with one main parameter: ``text_visible`` (text),
``url_is`` (url) and ``file_exists`` (path)::

    --assert 'text_visible:Order confirmed'
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from anydive.interfaces import Assertion

__all__ = ["KINDS", "BadAssertion", "assertion_from_mapping", "parse_assertion"]

KINDS: Final = ("text_visible", "element_state", "url_is", "file_exists", "http_json")
_SHORTHAND: Final = {"text_visible": "text", "url_is": "url", "file_exists": "path"}


class BadAssertion(ValueError):
    """An assertion could not be parsed."""


def parse_assertion(text: str) -> Assertion:
    """Parse one ``--assert`` value."""
    kind, sep, rest = text.partition(":")
    kind = kind.strip()
    if not sep or kind not in KINDS:
        raise BadAssertion(f"assertion must be KIND:VALUE with KIND one of {', '.join(KINDS)}")
    rest = rest.strip()
    if rest.startswith("{"):
        try:
            params = json.loads(rest)
        except ValueError as exc:
            raise BadAssertion(f"bad JSON in {kind} assertion: {exc}") from exc
        return assertion_from_mapping({"kind": kind, **params})
    if kind not in _SHORTHAND:
        raise BadAssertion(f"{kind} needs JSON parameters, e.g. {kind}:{{...}}")
    if not rest:
        raise BadAssertion(f"{kind} needs a value")
    return Assertion(kind, {_SHORTHAND[kind]: rest})


def assertion_from_mapping(data: Mapping[str, Any]) -> Assertion:
    """Build an assertion from ``{"kind": ..., **params}`` (MCP input and bench tasks)."""
    kind = data.get("kind")
    if kind not in KINDS:
        raise BadAssertion(f"unknown assertion kind {kind!r}; known: {', '.join(KINDS)}")
    params = {k: v for k, v in data.items() if k != "kind"}
    if isinstance(data.get("params"), Mapping):
        params = dict(data["params"])
    return Assertion(str(kind), params)
