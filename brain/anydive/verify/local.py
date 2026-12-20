"""Plain checks outside the screen: ``file_exists`` and ``http_json`` (A-8.3, C-10).

They never touch the executor session. A check that cannot be evaluated (unreadable file, server
unreachable, body not JSON) is ``unknown``, never ``pass`` (D-10).
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from anydive.interfaces import CheckResult, CheckVerdict

__all__ = ["check_file_exists", "check_http_json", "json_equal", "json_pointer"]

PASS, FAIL, UNKNOWN = CheckVerdict.PASS, CheckVerdict.FAIL, CheckVerdict.UNKNOWN

#: Largest file searched for ``contains``.
MAX_FILE_BYTES = 16 * 1024 * 1024
#: Largest HTTP body parsed.
MAX_HTTP_BYTES = 1024 * 1024
HTTP_TIMEOUT_S = 5.0


# --- file_exists ------------------------------------------------------------------------------


async def check_file_exists(params: Mapping[str, Any]) -> CheckResult:
    """Pass when ``path`` is a regular file and, if given, contains ``contains``."""
    raw = params.get("path")
    if not isinstance(raw, str) or not raw:
        return CheckResult(UNKNOWN, "file_exists needs a path")
    contains = params.get("contains")
    if contains is not None and not isinstance(contains, str):
        return CheckResult(UNKNOWN, "contains must be a string")
    return await asyncio.to_thread(_file_check, raw, contains)


def _file_check(raw: str, contains: str | None) -> CheckResult:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return CheckResult(UNKNOWN, "file_exists needs an absolute path")
    ref = f"file:{path}"
    try:
        if not path.exists():
            return CheckResult(FAIL, "file missing", ref)
        if not path.is_file():
            return CheckResult(FAIL, "not a regular file", ref)
        if contains is None:
            return CheckResult(PASS, "file exists", ref)
        if path.stat().st_size > MAX_FILE_BYTES:
            return CheckResult(UNKNOWN, f"file larger than {MAX_FILE_BYTES} bytes", ref)
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return CheckResult(UNKNOWN, f"cannot read file: {exc.strerror or type(exc).__name__}", ref)
    if contains in text:
        return CheckResult(PASS, "file contains the text", ref)
    return CheckResult(FAIL, "text not found in file", ref)


# --- http_json --------------------------------------------------------------------------------


async def check_http_json(
    params: Mapping[str, Any], allowed_hosts: Collection[str] | None = None
) -> CheckResult:
    """GET ``url``; pass when the JSON value at ``pointer`` (RFC 6901) equals ``equals``.

    Only ``http`` and ``https``; when ``allowed_hosts`` is given, only those hosts.
    """
    url, pointer = params.get("url"), params.get("pointer")
    if not isinstance(url, str) or not isinstance(pointer, str) or "equals" not in params:
        return CheckResult(UNKNOWN, "http_json needs url, pointer and equals")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return CheckResult(UNKNOWN, "http_json needs an http or https URL")
    if allowed_hosts is not None and parsed.hostname not in allowed_hosts:
        return CheckResult(UNKNOWN, f"host {parsed.hostname} is not allowed for checks")
    ref = f"http:{url}"
    fetched = await asyncio.to_thread(_get, url)
    if isinstance(fetched, str):
        return CheckResult(UNKNOWN, fetched, ref)
    status, body = fetched
    if 400 <= status < 500:
        return CheckResult(FAIL, f"HTTP {status}", ref)
    if not 200 <= status < 300:
        return CheckResult(UNKNOWN, f"HTTP {status}", ref)
    try:
        doc = json.loads(body)
    except ValueError:
        return CheckResult(UNKNOWN, "response is not JSON", ref)
    try:
        got = json_pointer(doc, pointer)
    except KeyError:
        return CheckResult(FAIL, f"no value at {pointer}", ref)
    if json_equal(got, params["equals"]):
        return CheckResult(PASS, f"{pointer} is {_short(got)}", ref)
    return CheckResult(FAIL, f"{pointer} is {_short(got)}", ref)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are not followed, so a check never reaches a host it was not given."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str) -> tuple[int, bytes] | str:
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")  # noqa: S310 - scheme checked by the caller
    try:
        with _OPENER.open(req, timeout=HTTP_TIMEOUT_S) as resp:
            body = resp.read(MAX_HTTP_BYTES + 1)
            if len(body) > MAX_HTTP_BYTES:
                return f"response larger than {MAX_HTTP_BYTES} bytes"
            return int(resp.status), body
    except urllib.error.HTTPError as exc:
        return int(exc.code), b""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or type(exc).__name__
        return f"request failed: {reason}"


def _short(value: Any) -> str:
    s = json.dumps(value, sort_keys=True)
    return s if len(s) <= 120 else s[:120] + "…"


def json_pointer(doc: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON pointer; raises KeyError when it does not resolve."""
    if pointer == "":
        return doc
    if not pointer.startswith("/"):
        raise KeyError(pointer)
    cur = doc
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, list):
            if not token.isdigit() or int(token) >= len(cur):
                raise KeyError(pointer)
            cur = cur[int(token)]
        elif isinstance(cur, dict) and token in cur:
            cur = cur[token]
        else:
            raise KeyError(pointer)
    return cur


def json_equal(a: Any, b: Any) -> bool:
    """JSON equality: ``true`` is not ``1``; ``1`` equals ``1.0``; order matters in arrays only."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and bool(a == b)
