"""A-8.6: ``anydive.trace.metrics`` gives the bench's C-11 numbers on recorded traces, read from
JSON lines and from the SQLite store, so the bench can switch to it without changing results."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from anydive.trace import SqliteTraceSink, load_trace, parse_jsonl
from anydive.trace import metrics as store_metrics

from anydive_bench import metrics as bench_metrics
from anydive_bench.prices import load_prices
from anydive_bench.trace import read_trace

RECORDED = sorted((Path(__file__).parent.parent / "fixtures" / "recorded").glob("*.jsonl"))


def _as_dict(m: bench_metrics.RunMetrics | store_metrics.RunMetrics) -> dict[str, object]:
    d = dataclasses.asdict(m)
    d["tokens"] = {k: dataclasses.asdict(v) for k, v in m.tokens.items()}
    return {k: d[k] for k in sorted(d)}


def _materialise(src: Path, tmp_path: Path) -> Path:
    path = tmp_path / "trace.jsonl"
    path.write_text(src.read_text().replace("{run_id}", "rec-1"))
    return path


@pytest.mark.parametrize("src", RECORDED, ids=[p.stem for p in RECORDED])
@pytest.mark.parametrize("success", [True, False])
async def test_store_metrics_equal_bench_metrics(src: Path, success: bool, tmp_path: Path) -> None:
    jsonl = _materialise(src, tmp_path)
    prices = load_prices()
    want = bench_metrics.run_metrics(read_trace(jsonl), success, prices, wall_ms=1234.5)

    got_jsonl = store_metrics.run_metrics(load_trace(jsonl), success, prices, wall_ms=1234.5)

    sink = SqliteTraceSink(tmp_path / "db" / "trace.db")
    for event in parse_jsonl(jsonl.read_text().splitlines()):
        await sink.write(event)
    await sink.aclose()
    got_db = store_metrics.run_metrics(
        load_trace(tmp_path / "db" / "trace.db"), success, prices, wall_ms=1234.5
    )

    assert _as_dict(got_jsonl) == _as_dict(want)
    assert _as_dict(got_db) == _as_dict(want)
    assert got_db.cost_usd == want.cost_usd
    assert got_db.tokens_in == want.tokens_in


def test_recorded_fixtures_are_present() -> None:
    assert len(RECORDED) >= 5
