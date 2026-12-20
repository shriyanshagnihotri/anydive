"""C-11 metrics as pure functions over trace rows (A-9, maintains C-11).

Clock rules (ADR-0006): ``results`` and ``frames`` carry executor-clock micros, ``model_calls``
and ``commands`` brain-clock micros. Every metric below uses one clock only, so the two never mix.

Bursts: executed commands (those with a result that has ``started_us`` and ``finished_us``,
excluding the ``stop`` declaration) sorted by ``started_us``. A new burst starts when the gap from
the previous command's ``finished_us`` to this command's ``started_us`` is over 500 ms.
``burst_gap_ms`` is the time between the ``started_us`` of the first commands of consecutive
bursts.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from anydive.proto import CommandRow, FrameRow, ModelCallRow, ResultRow

from anydive_bench.prices import PriceTable
from anydive_bench.trace import Trace

BURST_GAP_MS = 500.0
NOT_ACTIONS = frozenset({"stop"})


@dataclass(frozen=True, slots=True)
class Executed:
    """A command joined with its result, executor-clock times in micros."""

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
    """Every C-11 metric for one run. Lists hold one value per burst, call or command."""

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
        """All roles; None when any call's model was missing from the price table."""
        if not all(t.cost_known for t in self.tokens.values()):
            return None
        return sum(t.cost_usd for t in self.tokens.values())


def executed_commands(
    commands: Sequence[CommandRow], results: Sequence[ResultRow]
) -> list[Executed]:
    """Join commands and results; keep those that ran, sorted by start time."""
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
    """Split time-ordered commands into bursts; a gap over ``gap_ms`` starts a new burst."""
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


def first_action_ms(calls: Sequence[ModelCallRow]) -> list[float]:
    """Per model call: call start to first command ready (brain clock)."""
    return [
        (c.first_action_us - c.started_us) / 1000
        for c in calls
        if c.first_action_us is not None and c.first_action_us >= c.started_us
    ]


def exec_ms_by_type(executed: Sequence[Executed]) -> dict[str, tuple[float, ...]]:
    """Command start to finish, grouped by command type."""
    out: dict[str, list[float]] = {}
    for e in executed:
        out.setdefault(e.type, []).append((e.finished_us - e.started_us) / 1000)
    return {k: tuple(v) for k, v in sorted(out.items())}


def queue_wait_ms(results: Sequence[ResultRow]) -> list[float]:
    """Ready to start, from the executor's ``queue_wait_us``."""
    return [r.queue_wait_us / 1000 for r in results if r.queue_wait_us is not None]


def settle_ms(bursts: Sequence[Sequence[Executed]], frames: Sequence[FrameRow]) -> list[float]:
    """Last result of each burst to the next frame captured after it (executor clock).

    A burst with no later frame contributes nothing.
    """
    times = sorted(f.captured_at_us for f in frames)
    out: list[float] = []
    for b in bursts:
        end = max(e.finished_us for e in b)
        nxt = next((t for t in times if t >= end), None)
        if nxt is not None:
            out.append((nxt - end) / 1000)
    return out


def rejection_counts(results: Sequence[ResultRow]) -> tuple[int, int]:
    """(stale_frame, superseded) rejections."""
    codes = [str(r.error_code) for r in results if r.error_code is not None]
    return codes.count("stale_frame"), codes.count("superseded")


def token_totals(calls: Sequence[ModelCallRow], prices: PriceTable | None) -> dict[str, Tokens]:
    """Tokens and cost per role. Cost comes from the price table; a model missing from it falls
    back to the call's own ``cost_usd`` and is marked unknown when neither exists."""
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
    prices: PriceTable | None = None,
    wall_ms: float | None = None,
    gap_ms: float = BURST_GAP_MS,
) -> RunMetrics:
    """All C-11 metrics for one run. ``task_success`` comes from the bench's assertion checks."""
    executed = executed_commands(trace.commands, trace.results)
    bursts = segment_bursts(executed, gap_ms)
    stale, superseded = rejection_counts(trace.results)
    return RunMetrics(
        task_success=task_success,
        burst_gap_ms=tuple(burst_gaps_ms(bursts)),
        actions_per_burst=tuple(len(b) for b in bursts),
        first_action_ms=tuple(first_action_ms(trace.model_calls)),
        exec_ms=exec_ms_by_type(executed),
        queue_wait_ms=tuple(queue_wait_ms(trace.results)),
        settle_ms=tuple(settle_ms(bursts, trace.frames)),
        stale_rejections=stale,
        superseded_rejections=superseded,
        approvals_requested=len(trace.approvals),
        approvals_denied=sum(1 for a in trace.approvals if str(a.decision) == "deny"),
        tokens=token_totals(trace.model_calls, prices),
        wall_ms=wall_ms,
    )


def repeat_success_10(passes: int, runs: int) -> float:
    """Passes out of ten runs of one task, scaled when the repeat count is not ten."""
    if runs <= 0:
        raise ValueError("runs must be positive")
    if not 0 <= passes <= runs:
        raise ValueError("passes must be between 0 and runs")
    return 10.0 * passes / runs


def checks_by_assertion(trace: Trace) -> dict[str, str]:
    """Latest trace verdict per assertion (key: canonical assertion JSON)."""
    out: dict[str, str] = {}
    for c in trace.checks:
        try:
            key = canonical_assertion(json.loads(c.assertion_json))
        except ValueError:
            key = c.assertion_json
        out[key] = str(c.verdict)
    return out


def canonical_assertion(assertion: Mapping[str, object]) -> str:
    """Stable JSON for matching an assertion to a trace check row."""
    return json.dumps(assertion, sort_keys=True, separators=(",", ":"))
