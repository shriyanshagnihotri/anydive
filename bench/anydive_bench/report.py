"""Reports (A-9.4): C-11 metrics per model and per task group, medians with spread, as Markdown
and HTML, plus the R-1 and R-2 verdicts, per-task repeat success and calibration accuracy.

Everything is computed from ``results.jsonl`` and the traces, so a report can be rebuilt at any
time with ``anydive_bench report <out>``.
"""

from __future__ import annotations

import html
import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from anydive_bench.calibration import ClickScore, load_layout, score_trace
from anydive_bench.metrics import RunMetrics, repeat_success_10, run_metrics
from anydive_bench.prices import PriceTable
from anydive_bench.runner import RunRecord, load_records
from anydive_bench.stats import Summary, summarize
from anydive_bench.tasks import BENCH_DIR, GROUPS
from anydive_bench.trace import TraceError, read_trace

R1_MAX_BURST_GAP_MS = 2000.0
R2_MIN_SUCCESS = 0.70
R2_MIN_REPEAT_10 = 8.0
CORE_GROUPS = tuple(g for g in GROUPS if g != "calibration")


@dataclass(frozen=True, slots=True)
class Table:
    """A rendered-agnostic table."""

    title: str
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    note: str = ""


@dataclass(frozen=True, slots=True)
class RiskVerdict:
    """R-1 and R-2 for one model over the core groups."""

    model: str
    runs: int
    burst_gap: Summary | None
    success_rate: float
    worst_task: str
    worst_repeat_10: float
    min_repeats: int

    @property
    def r1(self) -> str:
        """PASS, STOP or n/a."""
        if self.burst_gap is None:
            return "n/a"
        return "PASS" if self.burst_gap.median <= R1_MAX_BURST_GAP_MS else "STOP"

    @property
    def r2(self) -> str:
        """PASS or STOP."""
        if self.runs == 0:
            return "n/a"
        ok = self.success_rate >= R2_MIN_SUCCESS and self.worst_repeat_10 >= R2_MIN_REPEAT_10
        return "PASS" if ok else "STOP"


@dataclass(frozen=True, slots=True)
class Scored:
    """A run record with its metrics (None when the trace could not be read)."""

    record: RunRecord
    metrics: RunMetrics | None
    clicks: tuple[ClickScore, ...] = ()


@dataclass(frozen=True, slots=True)
class Report:
    """Everything a report shows."""

    title: str
    meta: Mapping[str, Any]
    prices: PriceTable
    verdicts: tuple[RiskVerdict, ...]
    tables: tuple[Table, ...]
    errors: tuple[str, ...] = field(default_factory=tuple)


def score_records(
    out_dir: Path,
    records: Sequence[RunRecord],
    prices: PriceTable,
    web_dir: Path = BENCH_DIR / "fixtures" / "web",
) -> list[Scored]:
    """Compute metrics for every run from its trace."""
    out: list[Scored] = []
    for r in records:
        path = out_dir / r.trace
        try:
            trace = read_trace(path)
        except (OSError, TraceError):
            out.append(Scored(r, None))
            continue
        m = run_metrics(trace, r.success, prices, r.wall_ms)
        clicks: tuple[ClickScore, ...] = ()
        if r.calibration:
            clicks = tuple(score_trace(trace, load_layout(web_dir / r.calibration)))
        out.append(Scored(r, m, clicks))
    return out


def _pool(scored: Iterable[Scored], get: Callable[[RunMetrics], Iterable[float]]) -> list[float]:
    vals: list[float] = []
    for s in scored:
        if s.metrics is not None:
            vals.extend(get(s.metrics))
    return vals


def _per_run(scored: Iterable[Scored], get: Callable[[RunMetrics], float | None]) -> list[float]:
    vals: list[float] = []
    for s in scored:
        if s.metrics is not None:
            v = get(s.metrics)
            if v is not None:
                vals.append(v)
    return vals


def _cell(values: Sequence[float], digits: int = 0) -> str:
    s = summarize(values)
    return "-" if s is None else s.fmt(digits)


def _repeat10_by_task(scored: Sequence[Scored]) -> dict[str, tuple[int, int]]:
    acc: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for s in scored:
        acc[s.record.task_id][0] += int(s.record.success)
        acc[s.record.task_id][1] += 1
    return {k: (v[0], v[1]) for k, v in acc.items()}


METRIC_ROWS: tuple[tuple[str, Callable[[Sequence[Scored]], str]], ...] = (
    ("burst_gap_ms", lambda ss: _cell(_pool(ss, lambda m: m.burst_gap_ms))),
    ("actions_per_burst", lambda ss: _cell(_pool(ss, lambda m: m.actions_per_burst), 1)),
    ("first_action_ms", lambda ss: _cell(_pool(ss, lambda m: m.first_action_ms))),
    (
        "exec_ms (all types)",
        lambda ss: _cell(_pool(ss, lambda m: [v for vs in m.exec_ms.values() for v in vs])),
    ),
    ("queue_wait_ms", lambda ss: _cell(_pool(ss, lambda m: m.queue_wait_ms), 1)),
    ("settle_ms", lambda ss: _cell(_pool(ss, lambda m: m.settle_ms))),
    ("stale_rejections / run", lambda ss: _cell(_per_run(ss, lambda m: m.stale_rejections), 1)),
    (
        "superseded_rejections / run",
        lambda ss: _cell(_per_run(ss, lambda m: m.superseded_rejections), 1),
    ),
    ("tokens_in / run", lambda ss: _cell(_per_run(ss, lambda m: m.tokens_in))),
    ("tokens_cached / run", lambda ss: _cell(_per_run(ss, lambda m: m.tokens_cached))),
    ("tokens_out / run", lambda ss: _cell(_per_run(ss, lambda m: m.tokens_out))),
    ("cost_usd / run", lambda ss: _cell(_per_run(ss, lambda m: m.cost_usd), 4)),
    (
        "approvals_requested / run",
        lambda ss: _cell(_per_run(ss, lambda m: m.approvals_requested), 1),
    ),
    ("approvals_denied / run", lambda ss: _cell(_per_run(ss, lambda m: m.approvals_denied), 1)),
    ("wall_ms / run", lambda ss: _cell(_per_run(ss, lambda m: m.wall_ms))),
)


def _success_cell(ss: Sequence[Scored]) -> str:
    if not ss:
        return "-"
    passed = sum(s.record.success for s in ss)
    return f"{100 * passed / len(ss):.0f}% ({passed}/{len(ss)})"


def _repeat_cell(ss: Sequence[Scored]) -> str:
    per_task = _repeat10_by_task(ss)
    return _cell([repeat_success_10(p, n) for p, n in per_task.values()], 1)


def model_table(model: str, scored: Sequence[Scored]) -> Table:
    """C-11 metrics for one model: rows are metrics, columns are all core groups and each group."""
    groups = [g for g in CORE_GROUPS if any(s.record.group == g for s in scored)]
    cols: list[tuple[str, list[Scored]]] = [
        ("all", [s for s in scored if s.record.group in CORE_GROUPS])
    ]
    cols += [(g, [s for s in scored if s.record.group == g]) for g in groups]
    rows = [
        ("task_success", *(_success_cell(ss) for _, ss in cols)),
        ("repeat_success_10 (per task)", *(_repeat_cell(ss) for _, ss in cols)),
    ]
    rows += [(name, *(fn(ss) for _, ss in cols)) for name, fn in METRIC_ROWS]
    return Table(
        f"Model {model}: C-11 metrics",
        ("metric", *(c for c, _ in cols)),
        tuple(rows),
        "Cells: median (p10-p90, n). Pooled over bursts, calls or commands "
        "for timing metrics; one value per run for counts, tokens and cost.",
    )


def exec_table(models: Sequence[str], by_model: Mapping[str, Sequence[Scored]]) -> Table:
    """exec_ms by command type and model."""
    types = sorted(
        {t for ss in by_model.values() for s in ss if s.metrics for t in s.metrics.exec_ms}
    )

    def of_type(t: str) -> Callable[[RunMetrics], Iterable[float]]:
        return lambda x: x.exec_ms.get(t, ())

    rows = tuple((t, *(_cell(_pool(by_model[m], of_type(t))) for m in models)) for t in types)
    return Table("exec_ms by command type", ("type", *models), rows)


def task_table(models: Sequence[str], by_model: Mapping[str, Sequence[Scored]]) -> Table:
    """Passes out of runs per task and model."""
    tasks: dict[str, str] = {}
    for ss in by_model.values():
        for s in ss:
            tasks.setdefault(s.record.task_id, s.record.group)
    per = {m: _repeat10_by_task(by_model[m]) for m in models}
    rows = []
    for tid, group in sorted(tasks.items(), key=lambda kv: (GROUPS.index(kv[1]), kv[0])):
        cells = []
        for m in models:
            p, n = per[m].get(tid, (0, 0))
            cells.append(f"{p}/{n} ({repeat_success_10(p, n):.1f})" if n else "-")
        rows.append((tid, group, *cells))
    return Table(
        "Per task: passes/runs (repeat_success_10)", ("task", "group", *models), tuple(rows)
    )


def verdict_for(model: str, scored: Sequence[Scored]) -> RiskVerdict:
    """R-1 and R-2 for a model over the core groups."""
    core = [s for s in scored if s.record.group in CORE_GROUPS]
    per_task = _repeat10_by_task(core)
    worst = min(per_task.items(), key=lambda kv: repeat_success_10(*kv[1]), default=("-", (0, 1)))
    return RiskVerdict(
        model=model,
        runs=len(core),
        burst_gap=summarize(_pool(core, lambda m: m.burst_gap_ms)),
        success_rate=(sum(s.record.success for s in core) / len(core)) if core else 0.0,
        worst_task=worst[0],
        worst_repeat_10=repeat_success_10(*worst[1]) if core else 0.0,
        min_repeats=min((n for _, n in per_task.values()), default=0),
    )


def verdict_table(verdicts: Sequence[RiskVerdict]) -> Table:
    """R-1 and R-2 per model."""
    rows = tuple(
        (
            v.model,
            str(v.runs),
            v.burst_gap.fmt() if v.burst_gap else "-",
            v.r1,
            f"{100 * v.success_rate:.0f}%",
            f"{v.worst_task} {v.worst_repeat_10:.1f}",
            v.r2,
        )
        for v in verdicts
    )
    note = (
        f"R-1 stops when median burst_gap_ms > {R1_MAX_BURST_GAP_MS:.0f}. R-2 stops when "
        f"task success < {100 * R2_MIN_SUCCESS:.0f}% or any task has repeat_success_10 < "
        f"{R2_MIN_REPEAT_10:.0f}."
    )
    if any(0 < v.min_repeats < 10 for v in verdicts):
        note += " Fewer than 10 repeats per task: repeat_success_10 is scaled, not measured."
    return Table(
        "R-1 and R-2 (core groups)",
        ("model", "runs", "burst_gap_ms", "R-1", "task_success", "worst task (rs10)", "R-2"),
        rows,
        note,
    )


def calibration_table(
    models: Sequence[str], by_model: Mapping[str, Sequence[Scored]]
) -> Table | None:
    """Click accuracy by target size and model."""
    clicks = {m: [c for s in by_model[m] for c in s.clicks] for m in models}
    if not any(clicks.values()):
        return None
    sizes = sorted({c.size for cs in clicks.values() for c in cs}, reverse=True)
    rows = []
    for size in sizes:
        cells = []
        for m in models:
            cs = [c for c in clicks[m] if c.size == size]
            if not cs:
                cells.append("-")
                continue
            hits = sum(c.hit for c in cs)
            cells.append(f"{hits}/{len(cs)} hit, error {_cell([c.error_px for c in cs], 1)} px")
        rows.append((f"{size:g} px", *cells))
    return Table(
        "Calibration: click accuracy by target size",
        ("target size", *models),
        tuple(rows),
        "Error is the distance from the target centre in page pixels.",
    )


def build_report(out_dir: Path, prices: PriceTable, title: str = "AnyDive bench report") -> Report:
    """Score every run in ``out_dir`` and build the tables."""
    records = load_records(out_dir)
    meta_path = out_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    scored = score_records(out_dir, records, prices)
    models = list(dict.fromkeys(r.model for r in records))
    by_model = {m: [s for s in scored if s.record.model == m] for m in models}
    verdicts = tuple(verdict_for(m, by_model[m]) for m in models)
    tables = [verdict_table(verdicts)]
    tables += [model_table(m, by_model[m]) for m in models]
    tables += [exec_table(models, by_model), task_table(models, by_model)]
    cal = calibration_table(models, by_model)
    if cal:
        tables.append(cal)
    errors = tuple(f"{s.record.run_id}: {s.record.error}" for s in scored if s.record.error)
    errors += tuple(f"{s.record.run_id}: trace unreadable" for s in scored if s.metrics is None)
    return Report(title, meta, prices, verdicts, tuple(tables), errors)


def _price_note(r: Report) -> str:
    unverified = [k for k, v in r.prices.models.items() if not v.verified]
    note = f"Prices as of {r.prices.as_of}: {r.prices.source.strip()}"
    if unverified:
        note += f" Unverified prices: {', '.join(unverified)}."
    return note


def _meta_line(r: Report) -> str:
    m = r.meta
    return (
        f"Suite `{m.get('suite', '?')}`, driver `{m.get('driver', '?')}`, "
        f"{m.get('repeats', '?')} repeats, started {m.get('started_at', '?')}."
    )


def render_markdown(r: Report) -> str:
    """The report as Markdown."""

    def esc(text: str) -> str:
        return text.replace("|", "\\|")

    lines = [f"# {r.title}", "", _meta_line(r), "", _price_note(r), ""]
    if r.meta.get("driver") in ("mock", "replay"):
        lines += [
            "> Mock or replay run: numbers measure the bench harness and mocks, not a model.",
            "",
        ]
    for t in r.tables:
        lines += [
            f"## {t.title}",
            "",
            "| " + " | ".join(t.header) + " |",
            "|" + "---|" * len(t.header),
        ]
        lines += ["| " + " | ".join(esc(c) for c in row) + " |" for row in t.rows]
        if t.note:
            lines += ["", t.note]
        lines.append("")
    if r.errors:
        lines += ["## Run errors", ""] + [f"- {esc(e)}" for e in r.errors] + [""]
    return "\n".join(lines)


_CSS = """body{font:14px/1.45 system-ui,sans-serif;margin:32px;color:#0b1d33;background:#f5f8fb}
h1{color:#0b3d75}h2{margin-top:32px;color:#0b3d75}table{border-collapse:collapse;background:#fff}
th,td{border:1px solid #c9d6e3;padding:4px 10px;text-align:left;white-space:nowrap}
th{background:#e3eef8}.PASS{color:#06702b;font-weight:700}.STOP{color:#a1001d;font-weight:700}
.note{color:#44566c;max-width:900px}"""


def render_html(r: Report) -> str:
    """The report as one self-contained HTML page."""
    e = html.escape
    parts = [
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{e(r.title)}"
        f"</title><style>{_CSS}</style></head><body><h1>{e(r.title)}</h1>",
        f"<p>{e(_meta_line(r))}</p><p class='note'>{e(_price_note(r))}</p>",
    ]
    if r.meta.get("driver") in ("mock", "replay"):
        parts.append(
            "<p class='note'>Mock or replay run: numbers measure the bench harness "
            "and mocks, not a model.</p>"
        )
    for t in r.tables:
        head = "".join(f"<th>{e(h)}</th>" for h in t.header)
        body = "".join(
            "<tr>"
            + "".join(
                f"<td class='{e(c)}'>{e(c)}</td>" if c in ("PASS", "STOP") else f"<td>{e(c)}</td>"
                for c in row
            )
            + "</tr>"
            for row in t.rows
        )
        parts.append(
            f"<h2>{e(t.title)}</h2><table><thead><tr>{head}</tr></thead>"
            f"<tbody>{body}</tbody></table>"
        )
        if t.note:
            parts.append(f"<p class='note'>{e(t.note)}</p>")
    if r.errors:
        parts.append(
            "<h2>Run errors</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in r.errors) + "</ul>"
        )
    parts.append("</body></html>")
    return "\n".join(parts)


def write_report(out_dir: Path, prices: PriceTable, title: str = "AnyDive bench report") -> Report:
    """Build and write ``report.md`` and ``report.html`` into ``out_dir``."""
    r = build_report(out_dir, prices, title)
    (out_dir / "report.md").write_text(render_markdown(r), encoding="utf-8")
    (out_dir / "report.html").write_text(render_html(r), encoding="utf-8")
    return r


def verdict_lines(r: Report) -> list[str]:
    """Console summary of R-1 and R-2."""
    return [
        f"{v.model}: R-1 {v.r1} (median burst_gap_ms "
        f"{v.burst_gap.median if v.burst_gap else float('nan'):.0f}), "
        f"R-2 {v.r2} (task_success {100 * v.success_rate:.0f}%, worst repeat_success_10 "
        f"{v.worst_repeat_10:.1f} on {v.worst_task})"
        for v in r.verdicts
    ]
