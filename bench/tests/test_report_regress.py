"""Report building and rendering, and regression comparison, on synthetic run directories."""

from __future__ import annotations

import json
from pathlib import Path

from anydive_bench import regress
from anydive_bench.prices import load_prices
from anydive_bench.report import build_report, render_html, render_markdown, verdict_lines
from anydive_bench.runner import RunRecord, load_records
from tests.helpers import cmd, res


def _trace(gap_ms: float) -> str:
    """Three one-command bursts, ``gap_ms`` apart."""
    lines = []
    for i in range(3):
        cid = f"c{i}"
        lines += [cmd(cid), res(cid, i * gap_ms)]
    return "\n".join(lines) + "\n"


def _write_run(
    out: Path, task: str, group: str, model: str, rep: int, ok: bool, gap_ms: float
) -> RunRecord:
    run_id = f"{task}-{model.replace(':', '_')}-{rep}"
    d = out / "runs" / run_id
    d.mkdir(parents=True)
    (d / "trace.jsonl").write_text(_trace(gap_ms))
    return RunRecord(
        run_id=run_id,
        task_id=task,
        group=group,
        target="browser",
        model=model,
        repeat=rep,
        success=ok,
        outcome="success" if ok else "failure",
        verdicts=(),
        trace=f"runs/{run_id}/trace.jsonl",
        wall_ms=1000.0,
    )


def _out_dir(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    recs = []
    for rep in range(10):
        recs.append(_write_run(out, "todo-add-item", "easy", "mock:steady", rep, True, 900))
        recs.append(
            _write_run(out, "wizard-complete", "multi_step", "mock:steady", rep, True, 1100)
        )
        recs.append(_write_run(out, "todo-add-item", "easy", "mock:flaky", rep, rep < 9, 2600))
        recs.append(
            _write_run(out, "wizard-complete", "multi_step", "mock:flaky", rep, rep < 6, 2500)
        )
    (out / "results.jsonl").write_text("".join(r.to_json() + "\n" for r in recs))
    (out / "meta.json").write_text(
        json.dumps(
            {
                "suite": "unit",
                "driver": "mock",
                "models": ["mock:steady", "mock:flaky"],
                "repeats": 10,
                "started_at": "2026-12-20T00:00:00+00:00",
            }
        )
    )
    return out


def test_records_roundtrip(tmp_path: Path) -> None:
    out = _out_dir(tmp_path)
    recs = load_records(out)
    assert len(recs) == 40
    assert RunRecord.from_json(recs[0].to_json()) == recs[0]


def test_verdicts_follow_r1_r2(tmp_path: Path) -> None:
    r = build_report(_out_dir(tmp_path), load_prices())
    by = {v.model: v for v in r.verdicts}
    steady, flaky = by["mock:steady"], by["mock:flaky"]
    assert (steady.r1, steady.r2) == ("PASS", "PASS")
    assert steady.burst_gap is not None and steady.burst_gap.median == 1000
    # flaky: median gap 2550 ms > 2000 ms, wizard-complete 6/10 < 8
    assert (flaky.r1, flaky.r2) == ("STOP", "STOP")
    assert flaky.worst_task == "wizard-complete"
    assert flaky.worst_repeat_10 == 6.0
    assert any("R-2 STOP" in line for line in verdict_lines(r))


def test_render_markdown_and_html(tmp_path: Path) -> None:
    r = build_report(_out_dir(tmp_path), load_prices())
    md = render_markdown(r)
    assert "| mock:steady |" in md
    assert "Prices as of" in md
    assert "burst_gap_ms" in md
    html = render_html(r)
    assert html.startswith("<!doctype html>") or html.lower().startswith("<!doctype html>")
    assert "<table>" in html and "mock:flaky" in html
    assert "<script" not in html


def test_compare_flags_changes() -> None:
    base = {"t": {"success": True, "commands": 4, "bursts": 2, "burst_gap_ms_median": 1000.0}}
    same = {"t": {"success": True, "commands": 4, "bursts": 2, "burst_gap_ms_median": 1100.0}}
    assert regress.compare(base, same) == []
    slow = {"t": {**same["t"], "burst_gap_ms_median": 1400.0}}
    assert len(regress.compare(base, slow)) == 1
    broken = {"t": {**same["t"], "success": False, "commands": 3}}
    assert len(regress.compare(base, broken)) == 2
    assert regress.compare(base, {}) == ["t: not replayed"]
    assert regress.compare({}, same) == ["t: no baseline"]


def test_restore_placeholders() -> None:
    text = '{"path": "/x/runs/r1/tmp/a.txt", "url": "http://127.0.0.1:5/a?run=r1"}'
    out = regress.restore_placeholders(
        text, {"tmp": "/x/runs/r1/tmp", "base_url": "http://127.0.0.1:5", "run_id": "r1"}
    )
    assert out == '{"path": "{tmp}/a.txt", "url": "{base_url}/a?run={run_id}"}'


def test_recorded_fixtures_are_portable() -> None:
    rec = Path(__file__).parent.parent / "fixtures" / "recorded"
    files = sorted(rec.glob("*.jsonl"))
    assert len(files) == 5
    for f in files:
        text = f.read_text()
        assert "/Users/" not in text and "/home/" not in text and "127.0.0.1:" not in text
    baseline = json.loads((rec / "baseline.json").read_text())
    assert sorted(baseline) == sorted(f.stem for f in files)
