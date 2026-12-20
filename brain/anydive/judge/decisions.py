"""``DecisionsJudge``: a C-6 ``Judge`` on OpenRouter's Decisions API (A-6.4).

One ``noul`` question ("is this claim true?") over the newest frame and the readback text. The
answer is a probability; it becomes ``pass`` at or above ``pass_at``, ``fail`` at or below
``fail_at`` and ``unknown`` in between. A failed call is ``unknown`` too, never ``pass`` (D-10).
The model id comes from the ``judge`` role in C-9 config (e.g. ``openrouter:typesafe/jev-1.16``).
"""

from __future__ import annotations

import logging
from typing import Any, Final

from anydive.interfaces import CheckVerdict, Claim, Evidence, Verdict
from anydive.judge.calls import CallLog, JudgeCall
from anydive.judge.claims import readback_text
from anydive.providers.decisions import DecisionsClient, Question, image_part
from anydive.providers.errors import ProviderError

__all__ = ["DecisionsJudge"]

log = logging.getLogger(__name__)

_INSTRUCTIONS: Final = (
    "You verify a computer-use agent's work. Using only the screenshot and the readback text, "
    "is this statement true? Statement: {claim}"
)
_CRITERIA: Final = {
    "true": "The screenshot or readback clearly shows the statement holds",
    "false": "The evidence shows it does not hold, or shows something else instead",
}


class DecisionsJudge:
    """Judges a claim with one ``noul`` decision. ``last_cost_usd`` is the latest call's cost."""

    def __init__(
        self,
        client: DecisionsClient,
        model: str,
        *,
        pass_at: float = 0.85,
        fail_at: float = 0.15,
    ) -> None:
        if not 0.0 <= fail_at < pass_at <= 1.0:
            raise ValueError("need 0 <= fail_at < pass_at <= 1")
        self._client = client
        self.model = model
        self._pass_at = pass_at
        self._fail_at = fail_at
        self.last_cost_usd: float | None = None
        self.last_elapsed_ms: float | None = None
        self.calls = CallLog()

    def drain_model_calls(self) -> list[JudgeCall]:
        """Calls made since the last drain (for the C-7 trace)."""
        return self.calls.drain()

    async def judge(self, claim: Claim, evidence: Evidence) -> Verdict:
        """Never raises (except cancellation): errors come back as ``unknown``."""
        if not evidence.frames and not evidence.readbacks:
            return Verdict(CheckVerdict.UNKNOWN, 0.0, "no frame or readback to judge from")
        state: list[str | dict[str, Any]] = []
        if evidence.notes:
            state.append(evidence.notes)
        text = readback_text(evidence.readbacks)
        if text:
            state.append(text)
        for frame in evidence.frames[-1:]:
            state.append(image_part(frame.image.data, f"image/{frame.image.format}"))
        question = Question("noul", _INSTRUCTIONS.format(claim=claim.text), _CRITERIA)
        started = CallLog.now()
        try:
            result = await self._client.decide(self.model, state, {"holds": question})
        except ProviderError as exc:
            log.debug("decisions judge failed", exc_info=True)
            self.calls.add(
                JudgeCall("openrouter", self.model, started, CallLog.now(), error=exc.describe())
            )
            return Verdict(CheckVerdict.UNKNOWN, 0.0, f"judge call failed: {exc.describe()}")
        self.calls.add(
            JudgeCall(
                "openrouter",
                self.model,
                started,
                CallLog.now(),
                input_tokens=result.input_tokens,
                cost_usd=result.cost_usd,
            )
        )
        self.last_cost_usd = result.cost_usd
        self.last_elapsed_ms = result.elapsed_ms
        p = result.answers["holds"].noul
        if p is None:
            return Verdict(CheckVerdict.UNKNOWN, 0.0, "judge gave no probability")
        reason = f"{result.model} p(true)={p:.2f} in {result.elapsed_ms:.0f} ms"
        if p >= self._pass_at:
            return Verdict(CheckVerdict.PASS, p, reason)
        if p <= self._fail_at:
            return Verdict(CheckVerdict.FAIL, 1.0 - p, reason)
        return Verdict(CheckVerdict.UNKNOWN, max(p, 1.0 - p), reason)
