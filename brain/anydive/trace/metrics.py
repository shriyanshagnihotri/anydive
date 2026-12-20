"""C-11 metrics over a stored trace (A-8.6), as a Python API for the bench (A-9).

The rules and numbers are the bench's (``anydive_bench.metrics``, ADR-0008), so the bench can
switch to this module without its results changing; ``bench/tests/test_trace_metrics_parity.py``
checks that on recorded traces.

Clocks (ADR-0006): ``results`` and ``frames`` carry executor-clock micros, ``model_calls`` and
``commands`` brain-clock micros. No metric mixes the two.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from anydive.proto import CommandRow, FrameRow, ModelCallRow, ResultRow
from anydive.trace.model import Trace

__all__ = [
    "BURST_GAP_MS",
    "Executed",
    "PriceLookup",
    "RunMetrics",
    "Tokens",
    "burst_gaps_ms",
    "executed_commands",
    "metrics_for",
    "run_metrics",
    "segment_bursts",
]

#: Commands further apart than this belong to different bursts (C-11).
BURST_GAP_MS: Final = 500.0
#: Declarations, not actions.
NOT_ACTIONS: Final = frozenset({"stop"})


class PriceLookup(Protocol):
    """A price table: cost of one call, or None when the model is not listed."""

    def cost(
        self, model_ref: str, tokens_in: int, tokens_cached: int, tokens_out: int
    ) -> float | None: ...


@dataclass(frozen=True, slots=True)
class Executed:
    """A command joined with its result, executor-clock micros."""

    id: str
    type: str
    started_us: int
    finished_us: int
    queue_wait_us: int | None = None


@dataclass(frozen=True, slots=True)
class Tokens:
    """Token and cost totals for one model role."""

    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    cost_known: bool = True
    calls: int = 0


@dataclass(frozen=True, slots=True)
class RunMetrics:
    """Every C-11 metric of one run. Tuples hold one value per burst, call or command."""

    task_success: bool
    burst_gap_ms: tuple[float, ...] = ()
    actions_per_burst: tuple[int, ...] = ()
    first_action_ms: tuple[float, ...] = ()
    exec_ms: Mapping[str, tuple[float, ...]] = field(default_factory=dict)
    queue_wait_ms: tuple[float, ...] = ()
    settle_ms: tuple[float, ...] = ()
    stale_rejections: int = 0
    superseded_rejections: int = 0
    approvals_requested: int = 0
    approvals_denied: int = 0
    tokens: Mapping[str, Tokens] = field(default_factory=dict)
    wall_ms: float | None = None

    @property
    def tokens_in(self) -> int:
        """All roles."""
        return sum(t.tokens_in for t in self.tokens.values())

    @property
    def tokens_cached(self) -> int:
        """All roles."""
        return sum(t.tokens_cached for t in self.tokens.values())

    @property
    def tokens_out(self) -> int:
        """All roles."""
        return sum(t.tokens_out for t in self.tokens.values())

    @property
    def cost_usd(self) -> float | None:
        """All roles; None when any call's cost is unknown."""
        if not all(t.cost_known for t in self.tokens.values()):
            return None
        return sum(t.cost_usd for t in self.tokens.values())


def executed_commands(
    commands: Sequence[CommandRow], results: Sequence[ResultRow]
) -> list[Executed]:
    """Commands that ran (result with start and finish), without ``stop``, by start time."""
    types = {c.id: str(c.type) for c in commands}
    out = [
        Executed(r.id, types.get(r.id, "unknown"), r.started_us, r.finished_us, r.queue_wait_us)
        for r in results
        if r.started_us is not None and r.finished_us is not None
    ]
    out = [e for e in out if e.type not in NOT_ACTIONS]
    return sorted(out, key=lambda e: (e.started_us, e.finished_us))


def segment_bursts(
    executed: Sequence[Executed], gap_ms: float = BURST_GAP_MS
) -> list[list[Executed]]:
    """Split time-ordered commands into bursts; a gap over ``gap_ms`` starts a new one."""
    bursts: list[list[Executed]] = []
    for e in executed:
        if bursts and (e.started_us - bursts[-1][-1].finished_us) / 1000 <= gap_ms:
            bursts[-1].append(e)
        else:
            bursts.append([e])
    return bursts


def burst_gaps_ms(bursts: Sequence[Sequence[Executed]]) -> list[float]:
    """Start of each burst's first command minus the previous burst's first command."""
    starts = [b[0].started_us for b in bursts]
    return [(b - a) / 1000 for a, b in itertools.pairwise(starts)]


def _first_action_ms(calls: Sequence[ModelCallRow]) -> list[float]:
    return [
        (c.first_action_us - c.started_us) / 1000
        for c in calls
        if c.first_action_us is not None and c.first_action_us >= c.started_us
    ]


def _exec_ms(executed: Sequence[Executed]) -> dict[str, tuple[float, ...]]:
    out: dict[str, list[float]] = {}
    for e in executed:
        out.setdefault(e.type, []).append((e.finished_us - e.started_us) / 1000)
    return {k: tuple(v) for k, v in sorted(out.items())}


def _settle_ms(bursts: Sequence[Sequence[Executed]], frames: Sequence[FrameRow]) -> list[float]:
    times = sorted(f.captured_at_us for f in frames)
    out: list[float] = []
    for b in bursts:
        end = max(e.finished_us for e in b)
        nxt = next((t for t in times if t >= end), None)
        if nxt is not None:
            out.append((nxt - end) / 1000)
    return out


def _tokens(calls: Sequence[ModelCallRow], prices: PriceLookup | None) -> dict[str, Tokens]:
    acc: dict[str, Tokens] = {}
    for c in calls:
        tin, tcached, tout = c.input_tokens or 0, c.cached_tokens or 0, c.output_tokens or 0
        cost = prices.cost(f"{c.provider}:{c.model}", tin, tcached, tout) if prices else None
        if cost is None:
            cost = c.cost_usd
        prev = acc.get(str(c.role), Tokens())
        acc[str(c.role)] = Tokens(
            tokens_in=prev.tokens_in + tin,
            tokens_cached=prev.tokens_cached + tcached,
            tokens_out=prev.tokens_out + tout,
            cost_usd=prev.cost_usd + (cost or 0.0),
            cost_known=prev.cost_known and cost is not None,
            calls=prev.calls + 1,
        )
    return acc


def run_metrics(
    trace: Trace,
    task_success: bool,
    prices: PriceLookup | None = None,
    wall_ms: float | None = None,
    gap_ms: float = BURST_GAP_MS,
) -> RunMetrics:
    """All C-11 metrics of one run. ``task_success`` comes from the caller's assertion verdicts;
    cost per call comes from ``prices`` when it lists the model, else from the trace."""
    executed = executed_commands(trace.commands, trace.results)
    bursts = segment_bursts(executed, gap_ms)
    codes = [str(r.error_code) for r in trace.results if r.error_code is not None]
    return RunMetrics(
        task_success=task_success,
        burst_gap_ms=tuple(burst_gaps_ms(bursts)),
        actions_per_burst=tuple(len(b) for b in bursts),
        first_action_ms=tuple(_first_action_ms(trace.model_calls)),
        exec_ms=_exec_ms(executed),
        queue_wait_ms=tuple(
            r.queue_wait_us / 1000 for r in trace.results if r.queue_wait_us is not None
        ),
        settle_ms=tuple(_settle_ms(bursts, trace.frames)),
        stale_rejections=codes.count("stale_frame"),
        superseded_rejections=codes.count("superseded"),
        approvals_requested=len(trace.approvals),
        approvals_denied=sum(1 for a in trace.approvals if str(a.decision) == "deny"),
        tokens=_tokens(trace.model_calls, prices),
        wall_ms=wall_ms,
    )


def metrics_for(
    run: str | Path,
    home: Path | None = None,
    *,
    task_success: bool | None = None,
    prices: PriceLookup | None = None,
) -> RunMetrics:
    """:func:`run_metrics` of a stored run. Without ``task_success`` it is true when the run
    has check rows and every one passed."""
    from anydive.trace.api import load_trace

    trace = load_trace(run, home)
    if task_success is None:
        task_success = bool(trace.checks) and all(str(c.verdict) == "pass" for c in trace.checks)
    return run_metrics(trace, task_success, prices)
