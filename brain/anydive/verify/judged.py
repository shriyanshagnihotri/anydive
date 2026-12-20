"""``JudgedOracle``: ask a judge when the readback oracle cannot decide (A-6.4, D-10).

Wraps any C-6 ``Oracle``. A ``pass`` or ``fail`` from the inner oracle stands as it is. An
``unknown`` on a screen kind goes to the judge with evidence the executor produced: the newest
frame and a ``text`` readback, never the planner's account. The judge's ``pass`` or ``fail``
replaces the ``unknown``; anything else keeps it. The evidence reference starts with ``judge:``,
so a trace shows which verdicts came from the judge (and what the readback alone would say:
``unknown``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from typing import Final

from anydive.interfaces import (
    Assertion,
    CheckResult,
    CheckVerdict,
    Claim,
    Evidence,
    ExecutorSession,
    Judge,
    Oracle,
)
from anydive.judge.calls import JudgeCall
from anydive.judge.claims import claim_text
from anydive.proto import InspectArgs, InspectKind, ReadbackBody

__all__ = ["SCREEN_KINDS", "JudgedOracle"]

log = logging.getLogger(__name__)

#: Kinds a screenshot can speak to. ``http_json`` and ``file_exists`` are left to their oracles.
#: ``url_is`` is opt-in: headless browser frames show no address bar, and on the browser bench Jev
#: 1.16 answered one of four ``url_is`` checks with a confident false ``fail`` (the page showed the
#: confirmed order) and left the other three undecided.
SCREEN_KINDS: Final = frozenset({"text_visible", "element_state"})


class JudgedOracle:
    """An oracle whose ``unknown`` screen verdicts get a second opinion from a judge."""

    def __init__(
        self,
        inner: Oracle,
        judge: Judge,
        *,
        kinds: Collection[str] = SCREEN_KINDS,
        timeout_s: float = 20.0,
    ) -> None:
        self._inner = inner
        self._judge = judge
        self._kinds = frozenset(kinds)
        self._timeout_s = timeout_s

    def drain_model_calls(self) -> list[JudgeCall]:
        """The judge's model calls since the last drain (the loop traces them, A-6.7)."""
        drain = getattr(self._judge, "drain_model_calls", None)
        calls = drain() if callable(drain) else []
        return list(calls) if isinstance(calls, list) else []

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        """The inner verdict, or the judge's when the inner one is unknown. Never raises."""
        first = await self._inner.check(assertion, session)
        if first.verdict is not CheckVerdict.UNKNOWN or assertion.kind not in self._kinds:
            return first
        try:
            return await asyncio.wait_for(self._judged(assertion, session, first), self._timeout_s)
        except TimeoutError:
            return first
        except Exception:  # a judge must never take the run down
            log.debug("judge for %s failed", assertion.kind, exc_info=True)
            return first

    async def _judged(
        self, assertion: Assertion, session: ExecutorSession, first: CheckResult
    ) -> CheckResult:
        frame = session.latest_frame()
        readbacks: list[ReadbackBody] = []
        try:
            readbacks.append(await session.inspect(InspectArgs(kind=InspectKind.TEXT)))
        except Exception:  # no text readback on this target: the frame alone will do
            log.debug("text readback for the judge failed", exc_info=True)
        evidence = Evidence(
            frames=(frame,) if frame is not None else (), readbacks=tuple(readbacks)
        )
        verdict = await self._judge.judge(Claim(claim_text(assertion), assertion), evidence)
        if verdict.verdict is CheckVerdict.UNKNOWN:
            return first
        model = getattr(self._judge, "model", "judge")
        ref = f"judge:{model} c={verdict.confidence:.2f}"
        if frame is not None:
            ref += f" frame:{frame.frame_id}"
        return CheckResult(
            verdict.verdict, f"judge: {verdict.reason}; readback: {first.detail}", ref
        )
