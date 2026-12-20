"""Regression mode (A-9.6): replay recorded runs and compare with a stored baseline.

``fixtures/recorded/<task>.jsonl`` are recordings; ``fixtures/recorded/baseline.json`` holds, per
task, what a replay produced when the baseline was taken. A replay regresses when success flips,
the number of executed commands or bursts changes, or the median burst gap moves by more than
the tolerance (25 % or 150 ms, whichever is larger).
"""

from __future__ import annotations

import json
import shutil
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from anydive_bench.drivers.replay import RECORDED_DIR
from anydive_bench.metrics import executed_commands, run_metrics
from anydive_bench.runner import RunRecord
from anydive_bench.trace import read_trace

RECORDED_BASELINE = RECORDED_DIR / "baseline.json"
REL_TOLERANCE = 0.25
ABS_TOLERANCE_MS = 150.0


def summarize_run(out_dir: Path, record: RunRecord) -> dict[str, Any]:
    """The baseline fields for one replayed run."""
    trace = read_trace(out_dir / record.trace)
    m = run_metrics(trace, record.success)
    return {
        "success": record.success,
        "commands": len(executed_commands(trace.commands, trace.results)),
        "bursts": len(m.actions_per_burst),
        "burst_gap_ms_median": (
            round(statistics.median(m.burst_gap_ms), 1) if m.burst_gap_ms else None
        ),
    }


def compare(
    baseline: Mapping[str, Mapping[str, Any]], current: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Problems found; empty when the replay matches the baseline."""
    problems: list[str] = []
    for task, want in sorted(baseline.items()):
        got = current.get(task)
        if got is None:
            problems.append(f"{task}: not replayed")
            continue
        for key in ("success", "commands", "bursts"):
            if got[key] != want[key]:
                problems.append(f"{task}: {key} {want[key]} -> {got[key]}")
        a, b = want.get("burst_gap_ms_median"), got.get("burst_gap_ms_median")
        if (a is None) != (b is None):
            problems.append(f"{task}: burst_gap_ms_median {a} -> {b}")
        elif a is not None and b is not None:
            tol = max(REL_TOLERANCE * a, ABS_TOLERANCE_MS)
            if abs(b - a) > tol:
                problems.append(f"{task}: burst_gap_ms_median {a:.0f} -> {b:.0f} (tol {tol:.0f})")
    problems += [f"{t}: no baseline" for t in sorted(set(current) - set(baseline))]
    return problems


def restore_placeholders(text: str, values: Mapping[str, str]) -> str:
    """Put ``{tmp}``, ``{base_url}`` and ``{run_id}`` back in place of a run's values."""
    for name in ("tmp", "base_url", "run_id"):
        if values.get(name):
            text = text.replace(values[name], "{" + name + "}")
    return text


def record_runs(
    out_dir: Path, records: Sequence[RunRecord], base_url: str, dest: Path
) -> list[str]:
    """Copy each passing run's trace into ``dest`` as ``<task>.jsonl`` (first pass per task)."""
    dest.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for r in records:
        if not r.success or r.task_id in saved:
            continue
        run_dir = out_dir / Path(r.trace).parent
        values = {"tmp": str((run_dir / "tmp").resolve()), "base_url": base_url, "run_id": r.run_id}
        text = (out_dir / r.trace).read_text(encoding="utf-8")
        text = restore_placeholders(
            restore_placeholders(text, {"tmp": str(run_dir / "tmp")}), values
        )
        (dest / f"{r.task_id}.jsonl").write_text(text, encoding="utf-8")
        saved.append(r.task_id)
    return saved


def load_baseline(path: Path) -> dict[str, dict[str, Any]]:
    """Read the baseline file ({} when missing)."""
    if not path.exists():
        return {}
    data: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return data


def write_baseline(path: Path, current: Mapping[str, Mapping[str, Any]]) -> None:
    """Write the baseline file."""
    path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def clean_dir(path: Path) -> None:
    """Remove a previous output directory."""
    if path.exists():
        shutil.rmtree(path)
