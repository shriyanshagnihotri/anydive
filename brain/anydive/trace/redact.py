"""Redaction for trace export (A-8.5). On by default everywhere a trace leaves the store.

What is removed:

- typed text: the ``text`` argument of every ``text`` command becomes ``text_length`` (the C-7
  form for secure fields), whether or not the field was secure;
- what a person said or typed as the task, and text that echoes typed input: instruction
  text, the text a check looks for (``text_visible`` ``text``, ``element_state`` ``state.text``
  and ``state.value``, ``http_json`` ``equals`` and ``file_exists`` ``contains`` when they are
  strings), and the planner's own account in a ``stop`` command's ``reason``, become a
  :func:`fingerprint`: length and a short hash, so two exports can still be compared without
  showing the words; so does the ``detail`` of a verify-and-repair event, which quotes those
  check values;
- URL query strings and fragments, and user info, anywhere in a string;
- anything secret-looking: provider key and token formats, ``Bearer`` values, JWTs, private key
  blocks, ``password=...``-style pairs, long random-looking tokens, and the value of any mapping
  key that names a secret.

Ids, hashes, times and enum values are left alone. Strings in ``*_json`` columns are parsed,
redacted and re-serialised, so their structure survives.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

from anydive.proto import TraceEvent, TraceKind

__all__ = ["REDACTED", "fingerprint", "redact_event", "redact_text", "redact_url", "redact_value"]

REDACTED: Final = "[redacted]"

#: Row fields that are identifiers, hashes or enum values: never rewritten.
_KEEP: Final = frozenset(
    {
        "run_id",
        "id",
        "batch",
        "call_id",
        "based_on_frame",
        "frame_id",
        "hash",
        "check_id",
        "command_id",
        "display",
        "type",
        "kind",
        "role",
        "provider",
        "model",
        "status",
        "error_code",
        "verdict",
        "decision",
        "by",
        "outcome",
        "source",
        "version",
        "policy_hash",
        "config_hash",
        "stored_path",
        "started_at",
        "finished_at",
        "target",
        "class",
    }
)

_SECRET_KEY = re.compile(
    r"(pass(word|wd|phrase)?|pwd|secret|token|api[_-]?key|access[_-]?key|auth|cookie|session"
    r"|credential|private[_-]?key)",
    re.IGNORECASE,
)

_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s\"'<>`]+")

_SECRETS: Final = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*"),
)
_PAIR = re.compile(
    r"(?i)\b(pass(word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key)(\s*[:=]\s*)(\S+)"
)
#: A long token with letters and digits mixed, like a key or session id.
_RANDOM = re.compile(r"[A-Za-z0-9+/_=-]{32,}")


#: Event sources whose ``detail`` quotes the checks' expected values, which are often what was
#: typed (verify-and-repair: ``http_json {"equals": "Juniper"} fail``).
_QUOTING_SOURCES: Final = frozenset({"verify"})


def fingerprint(text: str) -> str:
    """``[redacted: <n> chars, sha256:<12 hex>]``: the length and a short hash of ``text``."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"[redacted: {len(text)} chars, sha256:{digest}]"


def _redact_assertion(data: dict[str, Any]) -> dict[str, Any]:
    """Fingerprint the screen text a C-10 assertion looks for; the rest is redacted as usual."""
    out = dict(data)
    for kind, key in (
        ("text_visible", "text"),
        ("http_json", "equals"),
        ("file_exists", "contains"),
    ):
        if out.get("kind") == kind and isinstance(out.get(key), str):
            out[key] = fingerprint(out[key])
    state = out.get("state")
    if out.get("kind") == "element_state" and isinstance(state, dict):
        out["state"] = {
            k: fingerprint(v) if k in ("text", "value") and isinstance(v, str) else v
            for k, v in state.items()
        }
    return out


def redact_url(url: str) -> str:
    """Drop user info, query and fragment; mark that a query or fragment was there."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return REDACTED
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    tail = "?" + REDACTED if parts.query or parts.fragment else ""
    return urlunsplit((parts.scheme, host, parts.path, "", "")) + tail


def _looks_random(token: str) -> bool:
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def redact_text(text: str) -> str:
    """Redact URLs' queries and secret-looking substrings in free text."""
    out = _URL.sub(lambda m: redact_url(m.group(0)), text)
    for pattern in _SECRETS:
        out = pattern.sub(REDACTED, out)
    out = _PAIR.sub(lambda m: f"{m.group(1)}{m.group(3)}{REDACTED}", out)
    return _RANDOM.sub(lambda m: REDACTED if _looks_random(m.group(0)) else m.group(0), out)


def redact_value(value: Any, key: str | None = None) -> Any:
    """Redact a JSON-like value; ``key`` is the mapping key it sits under, if any."""
    if key is not None and _SECRET_KEY.search(key) and value not in (None, ""):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {k: redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(v) for v in value]
    return value


def _redact_json_string(
    text: str,
    typed: bool = False,
    assertion: bool = False,
    stop: bool = False,
    event: bool = False,
) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return redact_text(text)
    if assertion and isinstance(data, dict):
        data = _redact_assertion(data)
    if typed and isinstance(data, dict) and isinstance(data.get("text"), str):
        data = {k: v for k, v in data.items() if k != "text"} | {"text_length": len(data["text"])}
    if stop and isinstance(data, dict) and isinstance(data.get("reason"), str):
        data = data | {"reason": fingerprint(data["reason"])}
    if event and isinstance(data, dict) and data.get("source") in _QUOTING_SOURCES:
        if isinstance(data.get("detail"), str):
            data = data | {"detail": fingerprint(data["detail"])}
    return json.dumps(redact_value(data), sort_keys=True)


def _redact_row(kind: TraceKind, row: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key in _KEEP or value is None or isinstance(value, int | float):
            out[key] = value  # ids, enums, times, counts and cost
        elif key == "evidence_ref" and isinstance(value, str):
            out[key] = redact_text(value)
        elif key.endswith("_json") and isinstance(value, str):
            ctype = str(row.get("type")) if kind is TraceKind.COMMAND else ""
            out[key] = _redact_json_string(
                value,
                typed=ctype == "text",
                assertion=key == "assertion_json",
                stop=ctype == "stop",
                event=kind is TraceKind.EVENT,
            )
        elif kind is TraceKind.INSTRUCTION and key == "text" and isinstance(value, str):
            out[key] = fingerprint(value)
        else:
            out[key] = redact_value(value, key)
    return out


def redact_event(event: TraceEvent) -> TraceEvent:
    """A redacted copy of ``event``; the original is not changed."""
    return TraceEvent(run_id=event.run_id, kind=event.kind, row=_redact_row(event.kind, event.row))
