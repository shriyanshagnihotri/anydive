"""Model calls a judge made, for the C-7 ``model_calls`` table (A-6.7).

A judge records one :class:`JudgeCall` per model call; the oracle that wraps it passes them on
through ``drain_model_calls``, and the loop writes each as a ``model_call`` row with role
``judge`` and counts its cost toward the run's budget.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

__all__ = ["CallLog", "JudgeCall"]


@dataclass(frozen=True, slots=True)
class JudgeCall:
    """One judge call. Times are ``time.monotonic_ns()`` values."""

    provider: str
    model: str
    started_ns: int
    finished_ns: int
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    error: str | None = None


class CallLog:
    """Collects calls until drained."""

    def __init__(self) -> None:
        self._calls: list[JudgeCall] = []

    def add(self, call: JudgeCall) -> None:
        """Record one call."""
        self._calls.append(call)

    def drain(self) -> list[JudgeCall]:
        """The calls recorded since the last drain, oldest first."""
        calls, self._calls = self._calls, []
        return calls

    @staticmethod
    def now() -> int:
        """The clock calls are timed with."""
        return time.monotonic_ns()
