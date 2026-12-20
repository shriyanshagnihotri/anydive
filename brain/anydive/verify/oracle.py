"""``ReadbackOracle``: the C-6 ``Oracle`` for the five C-10 assertion kinds (A-8.3).

| Kind | Evidence |
| --- | --- |
| ``text_visible`` | ``inspect`` text (accessibility tree when a target has no text readback) |
| ``element_state`` | ``inspect`` dom for a selector, accessibility (else dom) for role and name |
| ``url_is`` | ``readback.url`` (RFC 0004); ``unknown`` where a target reports none |
| ``file_exists`` | the file system of the brain's machine |
| ``http_json`` | one GET, no redirects |

Rules (D-10, A-8 brief): an oracle only reads (``inspect``, never input); a check it cannot
evaluate is ``unknown``, never ``pass``; secure field values are never read. ``check`` never
raises: executor errors, timeouts and bad parameters all come back as ``unknown``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any

from anydive.interfaces import Assertion, CheckResult, CheckVerdict, ExecutorSession
from anydive.verify.local import check_file_exists, check_http_json
from anydive.verify.screen import (
    Capabilities,
    check_element_state,
    check_text_visible,
    check_url_is,
)

__all__ = ["KINDS", "ReadbackOracle"]

log = logging.getLogger(__name__)

ScreenCheck = Callable[[Mapping[str, Any], ExecutorSession, Capabilities], Awaitable[CheckResult]]

_SCREEN: dict[str, ScreenCheck] = {
    "text_visible": check_text_visible,
    "element_state": check_element_state,
    "url_is": check_url_is,
}
#: The C-10 assertion kinds for version 0.1.
KINDS = frozenset({*_SCREEN, "file_exists", "http_json"})


class ReadbackOracle:
    """Judges assertions from readback and plain file or HTTP checks, never from the planner."""

    def __init__(
        self, *, timeout_s: float = 20.0, http_hosts: Collection[str] | None = None
    ) -> None:
        """``timeout_s`` bounds one check; ``http_hosts`` limits ``http_json`` (None: any)."""
        self._timeout_s = timeout_s
        self._http_hosts = frozenset(http_hosts) if http_hosts is not None else None

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        """Evaluate one assertion. Never raises (except cancellation)."""
        try:
            return await asyncio.wait_for(self._check(assertion, session), self._timeout_s)
        except TimeoutError:
            return CheckResult(CheckVerdict.UNKNOWN, f"check timed out after {self._timeout_s} s")
        except Exception as exc:  # an oracle must never take the run down
            log.debug("oracle %s failed", assertion.kind, exc_info=True)
            return CheckResult(CheckVerdict.UNKNOWN, f"check failed: {type(exc).__name__}: {exc}")

    async def _check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        params = assertion.params
        if assertion.kind == "file_exists":
            return await check_file_exists(params)
        if assertion.kind == "http_json":
            return await check_http_json(params, self._http_hosts)
        screen = _SCREEN.get(assertion.kind)
        if screen is None:
            return CheckResult(CheckVerdict.UNKNOWN, f"unknown assertion kind {assertion.kind!r}")
        return await screen(params, session, Capabilities(session))
