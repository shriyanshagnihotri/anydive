"""C-11 metric computations."""

from __future__ import annotations

import pytest

from anydive_bench.metrics import (
    Executed,
    burst_gaps_ms,
    canonical_assertion,
    checks_by_assertion,
    executed_commands,
    repeat_success_10,
    run_metrics,
    segment_bursts,
)
from anydive_bench.prices import parse_prices
from anydive_bench.trace import TraceError, parse_events
from tests.helpers import cmd, ev, res


def _ex(start_ms: float, dur_ms: float = 40, ctype: str = "click") -> Executed:
    return Executed(f"c{start_ms}", ctype, int(start_ms * 1000), int((start_ms + dur_ms) * 1000))


def test_gap_of_exactly_500ms_stays_in_burst() -> None:
    bursts = segment_bursts([_ex(0, 40), _ex(540, 40)])
    assert [len(b) for b in bursts] == [2]


def test_gap_over_500ms_starts_new_burst() -> None:
    bursts = segment_bursts([_ex(0, 40), _ex(541, 40)])
    assert [len(b) for b in bursts] == [1, 1]


def test_gap_measured_from_previous_finish_not_start() -> None:
    # Long command: 0..900 ms; next starts at 1000 ms, 100 ms after finish -> same burst.
    bursts = segment_bursts([_ex(0, 900), _ex(1000, 40)])
    assert len(bursts) == 1


def test_burst_gap_is_first_command_to_first_command() -> None:
    bursts = segment_bursts([_ex(0), _ex(100), _ex(1400), _ex(1450), _ex(2900)])
    assert [len(b) for b in bursts] == [2, 2, 1]
    assert burst_gaps_ms(bursts) == [1400.0, 1500.0]


def test_empty_and_single_burst_have_no_gaps() -> None:
    assert segment_bursts([]) == []
    assert burst_gaps_ms(segment_bursts([_ex(0)])) == []


def test_custom_gap_rule() -> None:
    assert len(segment_bursts([_ex(0, 0), _ex(300, 0)], gap_ms=200)) == 2


def test_executed_skips_unrun_and_stop_and_sorts() -> None:
    trace = parse_events(
        [
            cmd("a", "click", x=1, y=1),
            cmd("b", "text", text="hi"),
            cmd("c", "stop", outcome="done", reason="x"),
            cmd("d", "click", x=1, y=1),
            res("b", 100),
            res("a", 0),
            res("c", 200),
            res("d", 0, status="skipped", code="batch_halted"),
        ]
    )
    ex = executed_commands(trace.commands, trace.results)
    assert [e.id for e in ex] == ["a", "b"]
    assert ex[1].type == "text"


def _sample_trace_lines() -> list[str]:
    return [
        ev(
            "run",
            run_id="r-test",
            started_at="2026-12-20T10:00:00Z",
            target="mock",
            policy_hash="p",
            config_hash="c",
            outcome="success",
            version="0.1.0",
        ),
        ev(
            "model_call",
            call_id="m1",
            role="planner",
            provider="mock",
            model="steady",
            started_us=0,
            first_action_us=900_000,
            finished_us=1_000_000,
            input_tokens=1_000_000,
            cached_tokens=500_000,
            output_tokens=100_000,
        ),
        ev(
            "model_call",
            call_id="m2",
            role="planner",
            provider="mock",
            model="steady",
            started_us=1_100_000,
            first_action_us=2_000_000,
            input_tokens=0,
            output_tokens=0,
        ),
        ev(
            "frame",
            frame_id="f1",
            captured_at_us=50_000,
            display="main",
            width=1280,
            height=800,
            hash="a",
        ),
        cmd("a", "click", frame="f1", x=1, y=1),
        cmd("b", "text", text="x"),
        cmd("c", "click", frame="f1", x=1, y=1),
        res("a", 1000, 40, wait_ms=2),
        res("b", 1100, 20, wait_ms=4),
        ev(
            "frame",
            frame_id="f2",
            captured_at_us=1_300_000,
            display="main",
            width=1280,
            height=800,
            hash="b",
        ),
        res("c", 2400, 40, wait_ms=0),
        ev("result", id="d", status="rejected", error_code="stale_frame"),
        ev("result", id="e", status="rejected", error_code="superseded"),
        ev("result", id="g", status="rejected", error_code="stale_frame"),
        ev(
            "approval",
            command_id="c",
            **{"class": "submit_form"},
            requested_us=1,
            decision="deny",
            by="policy",
        ),
        ev(
            "check",
            check_id="k1",
            assertion_json='{"text":"Saved","kind":"text_visible"}',
            kind="text_visible",
            started_us=1,
            verdict="pass",
        ),
    ]


def test_run_metrics_end_to_end() -> None:
    prices = parse_prices(
        {
            "as_of": "2026-12-20",
            "models": {"mock:steady": {"input": 1.0, "cached_input": 0.1, "output": 5.0}},
        }
    )
    m = run_metrics(parse_events(_sample_trace_lines()), task_success=True, prices=prices)
    assert m.actions_per_burst == (2, 1)
    assert m.burst_gap_ms == (1400.0,)
    assert m.first_action_ms == (900.0, 900.0)
    assert m.exec_ms == {"click": (40.0, 40.0), "text": (20.0,)}
    assert m.queue_wait_ms == (2.0, 4.0, 0.0)
    # Burst 1 ends at 1120 ms; next frame at 1300 ms. Burst 2 has no later frame.
    assert m.settle_ms == (180.0,)
    assert (m.stale_rejections, m.superseded_rejections) == (2, 1)
    assert (m.approvals_requested, m.approvals_denied) == (1, 1)
    assert (m.tokens_in, m.tokens_cached, m.tokens_out) == (1_000_000, 500_000, 100_000)
    # 0.5M uncached * 1 + 0.5M cached * 0.1 + 0.1M out * 5 = 0.5 + 0.05 + 0.5
    assert m.cost_usd == pytest.approx(1.05)


def test_cost_unknown_when_model_not_priced() -> None:
    prices = parse_prices({"as_of": "x", "models": {}})
    m = run_metrics(parse_events(_sample_trace_lines()), task_success=False, prices=prices)
    assert m.cost_usd is None
    assert m.tokens["planner"].calls == 2


def test_cost_falls_back_to_trace_cost() -> None:
    line = ev(
        "model_call",
        call_id="m",
        role="judge",
        provider="x",
        model="y",
        started_us=0,
        input_tokens=10,
        cost_usd=0.25,
    )
    m = run_metrics(parse_events([line]), task_success=True, prices=None)
    assert m.cost_usd == pytest.approx(0.25)


def test_checks_matched_by_canonical_assertion() -> None:
    trace = parse_events(_sample_trace_lines())
    key = canonical_assertion({"kind": "text_visible", "text": "Saved"})
    assert checks_by_assertion(trace) == {key: "pass"}


@pytest.mark.parametrize(("passes", "runs", "want"), [(10, 10, 10.0), (8, 10, 8.0), (2, 3, 20 / 3)])
def test_repeat_success_10(passes: int, runs: int, want: float) -> None:
    assert repeat_success_10(passes, runs) == pytest.approx(want)


@pytest.mark.parametrize(("passes", "runs"), [(1, 0), (4, 3), (-1, 3)])
def test_repeat_success_10_rejects_bad_counts(passes: int, runs: int) -> None:
    with pytest.raises(ValueError):
        repeat_success_10(passes, runs)


def test_bad_trace_line_names_line() -> None:
    with pytest.raises(TraceError, match="line 2"):
        parse_events(
            [
                ev(
                    "frame",
                    frame_id="f",
                    captured_at_us=0,
                    display="d",
                    width=1,
                    height=1,
                    hash="h",
                ),
                '{"run_id": "r", "kind": "bogus", "row": {}}',
            ]
        )
