"""One-page, self-contained HTML run report (A-8.5).

No scripts, no external resources (a CSP meta tag forbids both), every value escaped. Sections:
summary, timeline (brain clock), steps (one per model call, with its role: planner, easy,
judge, repair, actor, ...), commands with their results, checks, approvals, events. Redacted
unless ``redact=False``; frames are listed by count only, never embedded.

A command belongs to the step of the latest planner-side model call (not judge or gate) that
started at or before the command became ready; commands before any call show no step.
"""

from __future__ import annotations

import html
import json
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from anydive.proto import CommandRow, ModelCallRow
from anydive.trace.metrics import run_metrics
from anydive.trace.model import Trace, trace_from_events
from anydive.trace.redact import redact_event

__all__ = ["Step", "export_html", "render_html", "steps_of"]

_ROLE_COLOURS: Final = {
    "planner": "#3b5bdb",
    "easy": "#2b8a3e",
    "judge": "#9c36b5",
    "repair": "#e8590c",
    "actor": "#0b7285",
    "gate": "#c92a2a",
    "voice": "#5c940d",
}
_OTHER: Final = "#868e96"
#: Roles whose calls check or gate, rather than plan, the commands that follow them.
_NOT_STEP_ROLES: Final = frozenset({"judge", "gate"})
_VERDICT_CLASS: Final = {"pass": "ok", "fail": "bad", "unknown": "warn"}
_ARGS_MAX: Final = 160

_CSS: Final = """
:root{--ink:#1c1f23;--mute:#6b7280;--line:#e5e7eb;--bg:#fafaf7;--ok:#2b8a3e;--bad:#c92a2a;
--warn:#b7791f}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.45 ui-sans-serif,-apple-system,"Segoe UI",sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 24px 60px}
h1{font-size:22px;margin:0 0 4px;font-family:ui-monospace,Menlo,monospace}
h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute);
margin:34px 0 10px;border-bottom:1px solid var(--line);padding-bottom:6px}
.meta{color:var(--mute)}.badge{display:inline-block;padding:2px 10px;border-radius:999px;
font-weight:600;font-size:12px;color:#fff;background:var(--mute);vertical-align:middle}
.badge.ok{background:var(--ok);color:#fff}.badge.bad{background:var(--bad);color:#fff}
.badge.warn{background:var(--warn);color:#fff}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;
margin-top:18px}.tile{background:#fff;border:1px solid var(--line);border-radius:8px;
padding:10px 12px}.tile b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.tile span{color:var(--mute);font-size:12px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);
font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);
vertical-align:top}th{background:#f3f4f6;font-weight:600;font-size:12px;color:#374151}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
code{font-family:ui-monospace,Menlo,monospace;font-size:12px;word-break:break-all}
.role{display:inline-block;padding:1px 8px;border-radius:4px;color:#fff;font-size:12px}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
.warn{color:var(--warn);font-weight:600}.legend{display:flex;gap:14px;flex-wrap:wrap;
margin:6px 0;color:var(--mute);font-size:12px}.legend i{display:inline-block;width:10px;
height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
svg{background:#fff;border:1px solid var(--line);border-radius:8px;width:100%;height:auto}
.note{color:var(--mute);font-size:12px;margin-top:6px}
"""


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _ms(us: int | None) -> str:
    return "" if us is None else f"{us / 1000:,.0f}"


def _colour(role: str) -> str:
    return _ROLE_COLOURS.get(role, _OTHER)


def _role_tag(role: str) -> str:
    return f'<span class="role" style="background:{_colour(role)}">{_e(role)}</span>'


@dataclass(frozen=True, slots=True)
class Step:
    """One model call and the commands that followed it."""

    index: int
    call: ModelCallRow
    commands: tuple[CommandRow, ...]

    @property
    def role(self) -> str:
        """planner, easy, judge, repair, actor, ..."""
        return str(self.call.role)


def steps_of(trace: Trace) -> tuple[list[Step], dict[str, Step]]:
    """Steps in call order, and the step of each command id."""
    calls = sorted(trace.model_calls, key=lambda c: c.started_us)
    planning = [c for c in calls if str(c.role) not in _NOT_STEP_ROLES]
    owner: dict[str, ModelCallRow] = {}
    for cmd in trace.commands:
        at = cmd.ready_us if cmd.ready_us is not None else cmd.announced_us
        if at is None:
            continue
        before = [c for c in planning if c.started_us <= at]
        if before:
            owner[cmd.id] = before[-1]
    steps: list[Step] = []
    by_cmd: dict[str, Step] = {}
    for i, call in enumerate(calls, start=1):
        cmds = tuple(c for c in trace.commands if owner.get(c.id) is call)
        step = Step(i, call, cmds)
        steps.append(step)
        for c in cmds:
            by_cmd[c.id] = step
    return steps, by_cmd


def _args_text(cmd: CommandRow) -> str:
    try:
        data = json.loads(cmd.args_json)
        text = json.dumps(data, sort_keys=True, separators=(", ", ": "))
    except ValueError:
        text = cmd.args_json
    return text if len(text) <= _ARGS_MAX else text[: _ARGS_MAX - 1] + "…"


def _table(header: Sequence[str], rows: Iterable[Sequence[str]], empty: str) -> str:
    body = "".join("<tr>" + "".join(cells) + "</tr>" for cells in rows)
    if not body:
        return f'<p class="note">{_e(empty)}</p>'
    head = "".join(f"<th>{_e(h)}</th>" for h in header)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _td(value: object, num: bool = False, raw: bool = False) -> str:
    inner = str(value) if raw else _e(value)
    return f'<td class="num">{inner}</td>' if num else f"<td>{inner}</td>"


# --- sections -------------------------------------------------------------------------------


def _end_us(trace: Trace) -> int:
    times = [0]
    times += [i.at_us for i in trace.instructions]
    times += [c.finished_us or c.started_us for c in trace.model_calls]
    times += [c.ready_us or c.announced_us or 0 for c in trace.commands]
    times += [c.finished_us or c.started_us for c in trace.checks]
    times += [a.decided_us or a.requested_us for a in trace.approvals]
    times += [e.at_us for e in trace.events]
    return max(times)


def _timeline(trace: Trace, steps: Sequence[Step]) -> str:
    width, left, lane_h = 1000, 92, 26
    lanes = ["model calls", "commands", "checks", "approvals", "events"]
    height = 30 + lane_h * len(lanes) + 24
    end = max(_end_us(trace), 1)
    span = width - left - 16

    def x(us: int | None) -> float:
        return left + span * (us or 0) / end

    def y(lane: int) -> int:
        return 20 + lane * lane_h

    parts: list[str] = []
    for i, name in enumerate(lanes):
        parts.append(
            f'<text x="8" y="{y(i) + 15}" font-size="11" fill="#6b7280">{_e(name)}</text>'
            f'<line x1="{left}" x2="{width - 16}" y1="{y(i) + lane_h - 2}" '
            f'y2="{y(i) + lane_h - 2}" stroke="#eef0f2"/>'
        )
    for s in steps:
        c = s.call
        x0, x1 = x(c.started_us), x(c.finished_us or c.started_us)
        parts.append(
            f'<rect x="{x0:.1f}" y="{y(0) + 4}" width="{max(x1 - x0, 2):.1f}" height="14" '
            f'rx="2" fill="{_colour(s.role)}"><title>step {s.index} {_e(s.role)} '
            f"{_e(c.model)}: {_ms(c.started_us)}-{_ms(c.finished_us)} ms</title></rect>"
        )
    _, by_cmd = steps_of(trace)
    for cmd in trace.commands:
        at = cmd.ready_us if cmd.ready_us is not None else cmd.announced_us
        if at is None:
            continue
        step = by_cmd.get(cmd.id)
        colour = _colour(step.role) if step else _OTHER
        parts.append(
            f'<rect x="{x(at) - 1:.1f}" y="{y(1) + 3}" width="3" height="16" fill="{colour}">'
            f"<title>{_e(cmd.type)} {_e(cmd.id)} ready at {_ms(at)} ms</title></rect>"
        )
    for chk in trace.checks:
        x0, x1 = x(chk.started_us), x(chk.finished_us or chk.started_us)
        cls = {"pass": "#2b8a3e", "fail": "#c92a2a"}.get(str(chk.verdict), "#b7791f")
        parts.append(
            f'<rect x="{x0:.1f}" y="{y(2) + 4}" width="{max(x1 - x0, 3):.1f}" height="14" '
            f'rx="2" fill="{cls}"><title>{_e(chk.kind)}: {_e(chk.verdict)}</title></rect>'
        )
    for ap in trace.approvals:
        x0, x1 = x(ap.requested_us), x(ap.decided_us or ap.requested_us)
        cls = "#2b8a3e" if str(ap.decision) == "allow" else "#c92a2a"
        parts.append(
            f'<rect x="{x0:.1f}" y="{y(3) + 4}" width="{max(x1 - x0, 3):.1f}" height="14" '
            f'rx="2" fill="{cls}"><title>{_e(ap.class_)} '
            f"{_e(ap.decision)} by {_e(ap.by)}</title></rect>"
        )
    for ev in trace.events:
        parts.append(
            f'<circle cx="{x(ev.at_us):.1f}" cy="{y(4) + 11}" r="5" fill="#495057">'
            f"<title>{_e(ev.kind)} at {_ms(ev.at_us)} ms</title></circle>"
        )
    for ins in trace.instructions:
        parts.append(
            f'<line x1="{x(ins.at_us):.1f}" x2="{x(ins.at_us):.1f}" y1="14" '
            f'y2="{height - 22}" stroke="#adb5bd" stroke-dasharray="3 3">'
            f"<title>instruction revision {ins.revision}</title></line>"
        )
    for frac in (0, 0.25, 0.5, 0.75, 1):
        us = int(end * frac)
        parts.append(
            f'<text x="{x(us):.1f}" y="{height - 6}" font-size="10" fill="#6b7280" '
            f'text-anchor="middle">{us / 1e6:.1f} s</text>'
        )
    svg = (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Run timeline">'
        + "".join(parts)
        + "</svg>"
    )
    roles = sorted({s.role for s in steps})
    legend = "".join(f'<span><i style="background:{_colour(r)}"></i>{_e(r)}</span>' for r in roles)
    return (
        f'<div class="legend">{legend}</div>{svg}<p class="note">Brain clock since run start. '
        "Command ticks take the colour of the step that issued them; dashed lines are "
        "instructions.</p>"
    )


def _tiles(trace: Trace) -> str:
    m = run_metrics(trace, task_success=False)
    verdicts = Counter(str(c.verdict) for c in trace.checks)
    gap = statistics.median(m.burst_gap_ms) if m.burst_gap_ms else None
    first = statistics.median(m.first_action_ms) if m.first_action_ms else None
    cost = sum((c.cost_usd or 0.0) for c in trace.model_calls)
    tiles = [
        ("duration", f"{_end_us(trace) / 1e6:.1f} s"),
        ("cost", f"{cost:.4f} USD"),
        ("model calls", str(len(trace.model_calls))),
        ("commands", str(len(trace.commands))),
        (
            "checks pass / fail / unknown",
            f"{verdicts['pass']} / {verdicts['fail']} / {verdicts['unknown']}",
        ),
        ("approvals asked / denied", f"{m.approvals_requested} / {m.approvals_denied}"),
        ("median burst gap", f"{gap:,.0f} ms" if gap is not None else "-"),
        ("median first action", f"{first:,.0f} ms" if first is not None else "-"),
        ("tokens in / cached / out", f"{m.tokens_in} / {m.tokens_cached} / {m.tokens_out}"),
        ("stale / superseded", f"{m.stale_rejections} / {m.superseded_rejections}"),
    ]
    return (
        '<div class="tiles">'
        + "".join(f"<div class=tile><b>{_e(v)}</b><span>{_e(k)}</span></div>" for k, v in tiles)
        + "</div>"
    )


def _steps_table(steps: Sequence[Step]) -> str:
    rows = []
    for s in steps:
        c = s.call
        types = Counter(str(cmd.type) for cmd in s.commands)
        first = (
            _ms(c.first_action_us - c.started_us)
            if c.first_action_us is not None and c.first_action_us >= c.started_us
            else ""
        )
        dur = _ms(c.finished_us - c.started_us) if c.finished_us is not None else ""
        rows.append(
            [
                _td(s.index, num=True),
                _td(_role_tag(s.role), raw=True),
                _td(f"{c.provider}:{c.model}"),
                _td(_ms(c.started_us), num=True),
                _td(first, num=True),
                _td(dur, num=True),
                _td(
                    f"{c.input_tokens or 0} / {c.cached_tokens or 0} / {c.output_tokens or 0}",
                    num=True,
                ),
                _td(f"{c.cost_usd:.4f}" if c.cost_usd is not None else "", num=True),
                _td(", ".join(f"{k} x{v}" for k, v in sorted(types.items()))),
                _td(c.error or ""),
            ]
        )
    return _table(
        [
            "step",
            "role",
            "model",
            "start ms",
            "first action ms",
            "duration ms",
            "tokens in / cached / out",
            "cost USD",
            "commands",
            "error",
        ],
        rows,
        "No model calls.",
    )


def _commands_table(trace: Trace, by_cmd: dict[str, Step]) -> str:
    results = {r.id: r for r in trace.results}
    rows = []
    for cmd in trace.commands:
        r = results.get(cmd.id)
        step = by_cmd.get(cmd.id)
        exec_ms = (
            _ms(r.finished_us - r.started_us)
            if r and r.started_us is not None and r.finished_us is not None
            else ""
        )
        status = str(r.status) if r else "no result"
        cls = "ok" if status == "succeeded" else "bad" if r else "warn"
        rows.append(
            [
                _td(step.index if step else "", num=True),
                _td(_role_tag(step.role) if step else "", raw=True),
                _td(f"<code>{_e(cmd.id)}</code>", raw=True),
                _td(cmd.type),
                _td(f"<code>{_e(_args_text(cmd))}</code>", raw=True),
                _td(_ms(cmd.ready_us), num=True),
                _td(f'<span class="{cls}">{_e(status)}</span>', raw=True),
                _td(str(r.error_code) if r and r.error_code else ""),
                _td(exec_ms, num=True),
                _td(_ms(r.queue_wait_us) if r and r.queue_wait_us is not None else "", num=True),
            ]
        )
    known = {c.id for c in trace.commands}
    for r in trace.results:
        if r.id in known:
            continue
        rows.append(
            [
                _td(""),
                _td(""),
                _td(f"<code>{_e(r.id)}</code>", raw=True),
                _td("(not traced)"),
                _td(""),
                _td(""),
                _td(f'<span class="bad">{_e(r.status)}</span>', raw=True),
                _td(str(r.error_code) if r.error_code else ""),
                _td(""),
                _td(_ms(r.queue_wait_us), num=True),
            ]
        )
    return _table(
        [
            "step",
            "role",
            "id",
            "type",
            "args",
            "ready ms",
            "status",
            "error",
            "exec ms",
            "queue ms",
        ],
        rows,
        "No commands.",
    )


def _checks_table(trace: Trace) -> str:
    rows = [
        [
            _td(c.kind),
            _td(
                f'<span class="{_VERDICT_CLASS.get(str(c.verdict), "warn")}">'
                f"{_e(c.verdict)}</span>",
                raw=True,
            ),
            _td(f"<code>{_e(c.assertion_json)}</code>", raw=True),
            _td(f"<code>{_e(c.evidence_ref or '')}</code>", raw=True),
            _td(_ms((c.finished_us or c.started_us) - c.started_us), num=True),
        ]
        for c in trace.checks
    ]
    return _table(["kind", "verdict", "assertion", "evidence", "ms"], rows, "No checks ran.")


def _approvals_table(trace: Trace) -> str:
    rows = []
    for a in trace.approvals:
        decision = str(a.decision or "")
        rows.append(
            [
                _td(f"<code>{_e(a.command_id)}</code>", raw=True),
                _td(a.class_),
                _td(
                    f'<span class="{"ok" if decision == "allow" else "bad"}">{_e(decision)}</span>',
                    raw=True,
                ),
                _td(a.by or ""),
                _td(_ms(a.requested_us), num=True),
                _td(_ms((a.decided_us - a.requested_us) if a.decided_us else None), num=True),
            ]
        )
    return _table(
        ["command", "class", "decision", "by", "asked at ms", "waited ms"],
        rows,
        "No approvals were needed.",
    )


def _events_table(trace: Trace) -> str:
    rows = [
        [
            _td(_ms(e.at_us), num=True),
            _td(e.kind),
            _td(f"<code>{_e(e.detail_json)}</code>", raw=True),
        ]
        for e in trace.events
    ]
    return _table(["at ms", "kind", "detail"], rows, "No takeovers, stops or errors.")


def _instructions(trace: Trace) -> str:
    rows = [
        [_td(i.revision, num=True), _td(i.source), _td(_ms(i.at_us), num=True), _td(i.text)]
        for i in trace.instructions
    ]
    return _table(["revision", "source", "at ms", "text"], rows, "No instruction recorded.")


def render_html(trace: Trace, *, redact: bool = True) -> str:
    """The report page for a loaded trace."""
    if redact:
        trace = trace_from_events(redact_event(e) for e in trace.raw)
    steps, by_cmd = steps_of(trace)
    run = trace.run
    outcome = str(run.outcome) if run else "unknown"
    badge = {"success": "ok", "failure": "bad", "error": "bad", "aborted": "warn"}.get(outcome, "")
    stored = sum(1 for f in trace.frames if f.stored_path)
    head = (
        f"<h1>{_e(trace.run_id or 'run')} <span class='badge {badge}'>{_e(outcome)}</span></h1>"
        f"<div class=meta>target {_e(run.target if run else '')} · started "
        f"{_e(run.started_at if run else '')} · finished {_e(run.finished_at if run else '')}"
        f" · AnyDive {_e(run.version if run else '')} · {len(trace.frames)} frames"
        f" ({stored} stored) · {'redacted' if redact else 'not redacted'}</div>"
    )
    body = "".join(
        [
            head,
            _tiles(trace),
            "<h2>Instructions</h2>",
            _instructions(trace),
            "<h2>Timeline</h2>",
            _timeline(trace, steps),
            "<h2>Steps and model calls</h2>",
            _steps_table(steps),
            "<h2>Commands</h2>",
            _commands_table(trace, by_cmd),
            "<h2>Checks</h2>",
            _checks_table(trace),
            "<h2>Approvals</h2>",
            _approvals_table(trace),
            "<h2>Events</h2>",
            _events_table(trace),
            '<p class="note">Generated by anydive.trace (C-7). Brain-clock times are ms since '
            "run start; exec and queue times are executor-clock.</p>",
        ]
    )
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'\">"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        f"<title>AnyDive run {_e(trace.run_id or '')}</title><style>{_CSS}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )


def export_html(run: str | Path, home: Path | None = None, *, redact: bool = True) -> str:
    """A self-contained HTML page for ``run``: timeline, commands with per-step model role,
    checks, approvals, model calls and cost. Redacted unless ``redact=False``."""
    from anydive.trace.api import load_trace

    return render_html(load_trace(run, home), redact=redact)
