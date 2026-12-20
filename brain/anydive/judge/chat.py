"""``ChatJudge``: a C-6 ``Judge`` on any chat model with images (A-6.4).

Used when the ``judge`` role names a chat model (with only an Anthropic key it resolves to
Claude, C-9). The model answers one line of JSON: ``{"verdict": "pass|fail|unknown",
"confidence": 0..1, "reason": "..."}``. Anything else is ``unknown`` (D-10).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Final

from anydive.interfaces import CheckVerdict, Claim, Evidence, ModelEventKind, ModelRequest, Verdict
from anydive.interfaces import Provider as ProviderProtocol
from anydive.judge.calls import CallLog, JudgeCall
from anydive.judge.claims import readback_text
from anydive.planner.results import image_block

__all__ = ["JUDGE_SYSTEM_PROMPT", "ChatJudge", "parse_verdict"]

log = logging.getLogger(__name__)

JUDGE_SYSTEM_PROMPT: Final = (
    "You verify a computer-use agent's work from evidence only: a screenshot and text read back "
    "from the screen. Decide whether the statement holds. Answer with one line of JSON and "
    'nothing else: {"verdict": "pass" | "fail" | "unknown", "confidence": 0.0-1.0, '
    '"reason": "<one short sentence>"}. Say "unknown" when the evidence does not settle it.'
)
_JSON = re.compile(r"\{.*\}", re.DOTALL)


def parse_verdict(text: str, min_confidence: float) -> Verdict:
    """The model's JSON answer as a verdict; a low-confidence pass or fail becomes unknown."""
    match = _JSON.search(text)
    try:
        data: Any = json.loads(match.group(0)) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return Verdict(CheckVerdict.UNKNOWN, 0.0, "judge answer was not JSON")
    try:
        verdict = CheckVerdict(str(data.get("verdict", "")).lower())
        confidence = float(data.get("confidence", 0.0))
    except (ValueError, TypeError):
        return Verdict(CheckVerdict.UNKNOWN, 0.0, "judge answer had no valid verdict")
    reason = str(data.get("reason", ""))[:300]
    if verdict is not CheckVerdict.UNKNOWN and confidence < min_confidence:
        return Verdict(CheckVerdict.UNKNOWN, confidence, f"low confidence: {reason}")
    return Verdict(verdict, confidence, reason)


class ChatJudge:
    """Judges a claim with one short chat call through any C-6 ``Provider``."""

    def __init__(
        self,
        provider: ProviderProtocol,
        model: str,
        *,
        min_confidence: float = 0.8,
        max_tokens: int = 200,
        provider_name: str = "anthropic",
    ) -> None:
        self._provider = provider
        self.model = model
        self._min_confidence = min_confidence
        self._max_tokens = max_tokens
        self._provider_name = provider_name
        self.calls = CallLog()

    def drain_model_calls(self) -> list[JudgeCall]:
        """Calls made since the last drain (for the C-7 trace)."""
        return self.calls.drain()

    async def judge(self, claim: Claim, evidence: Evidence) -> Verdict:
        """Never raises (except cancellation): errors come back as ``unknown``."""
        if not evidence.frames and not evidence.readbacks:
            return Verdict(CheckVerdict.UNKNOWN, 0.0, "no frame or readback to judge from")
        content: list[dict[str, Any]] = [{"type": "text", "text": f"Statement: {claim.text}"}]
        text = readback_text(evidence.readbacks)
        if text:
            content.append({"type": "text", "text": text})
        if evidence.notes:
            content.append({"type": "text", "text": evidence.notes})
        content.extend(image_block(frame.image) for frame in evidence.frames[-1:])
        request = ModelRequest(
            role="judge",
            model=self.model,
            system=JUDGE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": content}],
            max_tokens=self._max_tokens,
        )
        chunks: list[str] = []
        usage: dict[str, Any] = {}
        started = CallLog.now()
        error: str | None = None
        try:
            async for event in await self._provider.stream(request):
                if event.kind is ModelEventKind.TEXT:
                    chunks.append(event.text)
                elif event.kind is ModelEventKind.USAGE:
                    usage = {
                        "input_tokens": event.input_tokens,
                        "cached_tokens": event.cached_tokens,
                        "output_tokens": event.output_tokens,
                    }
                elif event.kind is ModelEventKind.DONE:
                    cost = getattr(event, "cost_usd", None)
                    if isinstance(cost, int | float):
                        usage["cost_usd"] = float(cost)
                elif event.kind is ModelEventKind.ERROR:
                    error = f"judge error: {event.error}"
                    break
        except Exception as exc:  # a judge must never take the run down
            log.debug("chat judge failed", exc_info=True)
            error = f"judge failed: {type(exc).__name__}"
        self.calls.add(
            JudgeCall(self._provider_name, self.model, started, CallLog.now(), error=error, **usage)
        )
        if error is not None:
            return Verdict(CheckVerdict.UNKNOWN, 0.0, error)
        return parse_verdict("".join(chunks), self._min_confidence)
