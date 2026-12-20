"""Calibration scoring, the price table and summaries."""

from __future__ import annotations

import pytest

from anydive_bench.calibration import Layout, Target, load_layout, score_clicks, score_trace
from anydive_bench.prices import PriceError, load_prices, parse_prices
from anydive_bench.stats import summarize
from anydive_bench.tasks import BENCH_DIR
from anydive_bench.trace import parse_events
from tests.helpers import cmd, ev

LAYOUT = Layout(1280, 800, (Target("A", 100, 100, 20, 20), Target("B", 500, 500, 8, 8)))


def test_click_at_centre_hits_with_zero_error() -> None:
    [s] = score_clicks([(110, 110)], 1.0, LAYOUT)
    assert s.hit and s.error_px == 0 and s.size == 20


def test_click_scaled_from_frame_pixels() -> None:
    # Frame 640 wide for a 1280 viewport: frame (55, 55) is page (110, 110).
    [s] = score_clicks([(55, 55)], 2.0, LAYOUT)
    assert s.hit and s.error_px == 0


def test_miss_and_error_distance() -> None:
    scores = score_clicks([(110, 110), (510, 504)], 1.0, LAYOUT)
    assert scores[1].hit is False
    assert scores[1].error_px == pytest.approx(6.0)


def test_extra_and_missing_clicks() -> None:
    assert len(score_clicks([(1, 1)] * 5, 1.0, LAYOUT)) == 2
    assert len(score_clicks([], 1.0, LAYOUT)) == 0


def test_score_trace_uses_frame_width() -> None:
    trace = parse_events(
        [
            ev(
                "frame",
                frame_id="f1",
                captured_at_us=0,
                display="d",
                width=640,
                height=400,
                hash="h",
            ),
            cmd("c1", "click", frame="f1", x=55, y=55),
            cmd("c2", "text", text="nope"),
            cmd("c3", "click", x=504, y=504),
        ]
    )
    scores = score_trace(trace, LAYOUT)
    assert [s.hit for s in scores] == [True, True]


def test_repo_layout_targets_fit_viewport() -> None:
    layout = load_layout(BENCH_DIR / "fixtures" / "web" / "calibration.json")
    assert len(layout.targets) == 12
    for t in layout.targets:
        assert 0 <= t.x and t.x + t.w <= layout.viewport_width
        assert 0 <= t.y and t.y + t.h <= layout.viewport_height


def test_price_cost_formula() -> None:
    table = parse_prices(
        {"as_of": "d", "models": {"p:m": {"input": 2, "cached_input": 0.5, "output": 10}}}
    )
    assert table.cost("p:m", 1_000_000, 400_000, 100_000) == pytest.approx(1.2 + 0.2 + 1.0)
    assert table.cost("p:m", 10, 50, 0) == pytest.approx(10 * 0.5 / 1e6)  # cached capped
    assert table.cost("p:other", 1, 0, 0) is None


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"as_of": "d", "models": {"nocolon": {"input": 1, "output": 1}}},
        {"as_of": "d", "models": {"a:b": {"input": -1, "output": 1}}},
        {"as_of": "d", "models": {"a:b": {"output": 1}}},
    ],
)
def test_bad_price_tables(raw: dict[str, object]) -> None:
    with pytest.raises(PriceError):
        parse_prices(raw)


def test_repo_price_table_loads() -> None:
    table = load_prices()
    assert table.as_of and "anthropic:claude-sonnet-5-5" in table.models


def test_summarize() -> None:
    assert summarize([]) is None
    one = summarize([5])
    assert one is not None and (one.median, one.p10, one.p90) == (5, 5, 5)
    s = summarize(list(range(1, 12)))
    assert s is not None
    assert s.median == 6 and s.p10 == 2 and s.p90 == 10 and s.n == 11
    assert s.fmt() == "6 (2-10, n=11)"
