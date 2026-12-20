"""Tests for the loop's C-11 metrics and the non-blocking trace writer (A-5.4, A-5.6)."""

from __future__ import annotations

import asyncio

from anydive.loop.metrics import MetricsRecorder, bursts
from anydive.loop.trace import TraceWriter
from anydive.proto import (
    CommandType,
    ResultBody,
    ResultErrorCode,
    ResultStatus,
    TraceEvent,
    TraceKind,
)


def result(start_ms: int, end_ms: int, code: ResultErrorCode | None = None) -> ResultBody:
    status = ResultStatus.SUCCEEDED if code is None else ResultStatus.REJECTED
    return ResultBody(
        id="c",
        status=status,
        error_code=code,
        started_us=start_ms * 1000,
        finished_us=end_ms * 1000,
        held_modifiers=[],
    )


def test_bursts_split_on_gaps_over_500_ms() -> None:
    spans = [(0, 40), (100, 140), (600, 700), (1300, 1340), (1700, 1800)]
    groups = bursts([(a * 1000, b * 1000) for a, b in spans])
    assert [len(g) for g in groups] == [3, 2]  # 600-140 <= 500; 1300-700 > 500


def test_recorder_builds_c11_numbers() -> None:
    rec = MetricsRecorder()
    for start, end in [(0, 40), (100, 140), (1500, 1540), (1600, 1640), (3000, 3040)]:
        rec.add_result(CommandType.CLICK, result(start, end))
    rec.add_result(CommandType.STOP, result(9000, 9001))
    rec.add_result(
        CommandType.CLICK,
        ResultBody(
            id="x",
            status=ResultStatus.REJECTED,
            error_code=ResultErrorCode.STALE_FRAME,
            held_modifiers=[],
        ),
    )
    rec.first_action_ms += [800.0, 1200.0, 1000.0]
    rec.add_model_call(1000, 800, 50, 0.002)
    rec.add_model_call(1200, 900, 40, None)
    m = rec.build()
    assert m.burst_gap_ms == (1500.0, 1500.0)
    assert m.actions_per_burst == (2, 2, 1)
    assert m.median_burst_gap_ms == 1500.0
    assert m.median_first_action_ms == 1000.0
    assert m.stale_rejections == 1
    assert (m.model_calls, m.tokens_in, m.tokens_cached, m.tokens_out) == (2, 2200, 1700, 90)
    assert m.cost_usd == 0.002


def test_empty_metrics_have_no_medians() -> None:
    m = MetricsRecorder().build()
    assert m.median_burst_gap_ms is None and m.median_first_action_ms is None


class SlowSink:
    def __init__(self) -> None:
        self.rows: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        await asyncio.sleep(0.01)
        self.rows.append(event)


class BrokenSink:
    calls = 0

    async def write(self, event: TraceEvent) -> None:
        self.calls += 1
        raise OSError("disk full")


async def test_trace_writer_never_blocks_and_drains_on_close() -> None:
    sink = SlowSink()
    writer = TraceWriter(sink, "r1")
    writer.start()
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    for i in range(20):
        writer.event(i, "error", detail="x")
    assert loop.time() - t0 < 0.01
    await writer.aclose()
    assert len(sink.rows) == 20
    assert sink.rows[0].kind is TraceKind.EVENT


async def test_trace_writer_survives_a_failing_sink() -> None:
    sink = BrokenSink()
    writer = TraceWriter(sink, "r1")
    writer.start()
    writer.event(1, "error")
    writer.event(2, "error")
    await writer.aclose()
    assert sink.calls == 1
