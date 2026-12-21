"""A-8.5 HTML run report and A-8.6 metrics_for."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from a8_trace_fixtures import RUN, SECRET, TYPED, ev, model_call, synthetic_run

from anydive.proto import TraceKind
from anydive.trace import (
    SqliteTraceSink,
    export_html,
    load_trace,
    metrics_for,
    render_html,
    trace_from_events,
)
from anydive.trace.report import steps_of


@pytest.fixture
async def home(tmp_path: Path) -> Path:
    events = synthetic_run()
    # A-6's verify-and-repair turn, after the first planner turn; also a hostile instruction
    events.insert(10, model_call(9, "repair", 1_600_000, 1_800_000, 0.003))
    events.insert(
        2,
        ev(
            TraceKind.INSTRUCTION,
            {
                "revision": 2,
                "source": "voice",
                "text": "<script>alert(1)</script> & go",
                "at_us": 20,
            },
        ),
    )
    sink = SqliteTraceSink.for_run(tmp_path / "runs", RUN)
    for e in events:
        await sink.write(e)
    await sink.aclose()
    return tmp_path


def test_report_is_self_contained_and_redacted(home: Path, tmp_path: Path) -> None:
    page = export_html(RUN, home)
    (tmp_path / "report.html").write_text(page)
    assert page.startswith("<!doctype html>")
    assert "default-src 'none'" in page
    assert not re.search(r"<script|src=|href=|@import|url\(", page)
    assert "alert(1)" not in page  # instruction text is fingerprinted when redacted
    assert TYPED not in page and SECRET not in page and "abc123def456" not in page
    assert "text_length" in page
    for section in (
        "Timeline",
        "Steps and model calls",
        "Commands",
        "Checks",
        "Approvals",
        "Events",
    ):
        assert f"<h2>{section}</h2>" in page
    for role in ("planner", "easy", "judge", "repair"):
        assert f">{role}</span>" in page
    assert "0.0180 USD" in page  # 0.012 + 0.001 + 0.002 + 0.003
    assert "stale_frame" in page


def test_unredacted_report_on_request(home: Path) -> None:
    page = export_html(RUN, home, redact=False)
    assert TYPED in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; go" in page  # escaped, never raw
    assert "<script>" not in page


def test_commands_belong_to_the_latest_planning_call() -> None:
    trace = trace_from_events(synthetic_run())
    steps, by_cmd = steps_of(trace)
    assert [s.role for s in steps] == ["planner", "easy", "judge"]
    assert {c: s.role for c, s in by_cmd.items()} == {
        "c1": "planner",
        "c2": "planner",
        "c3": "planner",
        "c4": "easy",
        "c5": "easy",
    }
    assert steps[2].commands == ()  # the judge plans nothing


def test_render_handles_an_empty_trace() -> None:
    page = render_html(trace_from_events([]))
    assert "No commands." in page and "No model calls." in page


def test_metrics_for_a_stored_run(home: Path) -> None:
    m = metrics_for(RUN, home)
    assert m.task_success is False  # one check failed
    assert m.stale_rejections == 1
    assert m.approvals_denied == 1
    assert set(m.tokens) == {"planner", "easy", "judge", "repair"}
    assert m.cost_usd == pytest.approx(0.018)
    assert m.actions_per_burst and sum(m.actions_per_burst) == 5  # c1-c4, rejected c9; not stop
    assert metrics_for(RUN, home, task_success=True).task_success
    assert load_trace(RUN, home).model_calls[1].role == "repair"


def test_outcome_badge_text_stays_white_on_its_colour() -> None:
    """``.ok``/``.bad``/``.warn`` colour text; on a badge that made the label invisible."""
    from anydive.trace.report import _CSS

    css = re.sub(r"\s+", "", _CSS)
    for kind in ("ok", "bad", "warn"):
        rule = re.search(rf"\.badge\.{kind}\{{([^}}]*)\}}", css)
        assert rule is not None and "color:#fff" in rule.group(1)
