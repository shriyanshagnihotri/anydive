"""Per-run C-11 metrics the loop measures itself: burst gaps, first action, tokens and cost.

The rules follow ADR-0008 so the loop's numbers match the bench's numbers for the same run:

- executed commands are those whose result has ``started_us`` and ``finished_us``, except the
  ``stop`` declaration, sorted by ``started_us`` (executor clock);
- a new burst starts when a command starts more than 500 ms after the previous one finished;
- ``burst_gap_ms`` is the time between the first commands of consecutive bursts;
- ``first_action_ms`` is from model call start to the first command sent ready (brain clock).
"""

from __future__ import annotations

import itertools
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from anydive.proto import CommandType, ResultBody, ResultErrorCode

__all__ = ["BURST_GAP_US", "MetricsRecorder", "RunMetrics", "bursts"]

#: Two commands further apart than this belong to different bursts (C-11).
BURST_GAP_US: Final = 500_000


def bursts(spans: Sequence[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Group ``(started_us, finished_us)`` spans into bursts (ADR-0008)."""
    out: list[list[tuple[int, int]]] = []
    for span in sorted(spans):
        if out and span[0] - out[-1][-1][1] <= BURST_GAP_US:
            out[-1].append(span)
        else:
            out.append([span])
    return out


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


@dataclass(frozen=True, slots=True)
class RunMetrics:
    """The C-11 numbers of one run."""

    burst_gap_ms: tuple[float, ...] = ()
    actions_per_burst: tuple[int, ...] = ()
    first_action_ms: tuple[float, ...] = ()
    stale_rejections: int = 0
    superseded_rejections: int = 0
    model_calls: int = 0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    approvals_requested: int = 0
    approvals_denied: int = 0

    @property
    def median_burst_gap_ms(self) -> float | None:
        """Median burst gap; R-1 stops the project when it is above 2,000 ms."""
        return _median(self.burst_gap_ms)

    @property
    def median_first_action_ms(self) -> float | None:
        """Median time from model call start to the first ready command."""
        return _median(self.first_action_ms)


@dataclass(slots=True)
class MetricsRecorder:
    """Collects what one run did; :meth:`build` turns it into :class:`RunMetrics`."""

    spans: list[tuple[int, int]] = field(default_factory=list)
    first_action_ms: list[float] = field(default_factory=list)
    stale: int = 0
    superseded: int = 0
    model_calls: int = 0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    approvals_requested: int = 0
    approvals_denied: int = 0

    def add_result(self, ctype: CommandType, result: ResultBody) -> None:
        """Count one command result."""
        if result.error_code is ResultErrorCode.STALE_FRAME:
            self.stale += 1
        elif result.error_code is ResultErrorCode.SUPERSEDED:
            self.superseded += 1
        if ctype is CommandType.STOP:
            return
        if result.started_us is not None and result.finished_us is not None:
            self.spans.append((result.started_us, result.finished_us))

    def add_model_call(
        self, tokens_in: int, tokens_cached: int, tokens_out: int, cost_usd: float | None
    ) -> None:
        """Count one model call's usage."""
        self.model_calls += 1
        self.tokens_in += tokens_in
        self.tokens_cached += tokens_cached
        self.tokens_out += tokens_out
        self.cost_usd += cost_usd or 0.0

    def build(self) -> RunMetrics:
        """The metrics so far."""
        groups = bursts(self.spans)
        firsts = [g[0][0] for g in groups]
        gaps = tuple((b - a) / 1000 for a, b in itertools.pairwise(firsts))
        return RunMetrics(
            burst_gap_ms=gaps,
            actions_per_burst=tuple(len(g) for g in groups),
            first_action_ms=tuple(self.first_action_ms),
            stale_rejections=self.stale,
            superseded_rejections=self.superseded,
            model_calls=self.model_calls,
            tokens_in=self.tokens_in,
            tokens_cached=self.tokens_cached,
            tokens_out=self.tokens_out,
            cost_usd=round(self.cost_usd, 6),
            approvals_requested=self.approvals_requested,
            approvals_denied=self.approvals_denied,
        )
