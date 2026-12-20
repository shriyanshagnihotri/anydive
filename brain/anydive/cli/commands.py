"""Handlers for each ``anydive`` subcommand. Each takes the parsed arguments and returns an
exit code from :mod:`anydive.cli.codes`."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import importlib
import json
import sys
from pathlib import Path
from typing import Any

from anydive.cli import codes
from anydive.cli import executor as lifecycle
from anydive.cli.approval import Approver, NoTerminalApprover, TerminalApprover
from anydive.cli.assertions import BadAssertion, parse_assertion
from anydive.cli.doctor import Status, chrome_from_env, render, run_checks
from anydive.cli.paths import find_bench_dir, find_binary
from anydive.cli.policy import PolicyUnavailable
from anydive.cli.progress import Listener, LivePrinter
from anydive.cli.runner import RunRequest, execute
from anydive.config import Config, ConfigError, load_config
from anydive.loop import Budgets, RunOutcome
from anydive.loop.live import summary
from anydive.trace import TraceError, export_html, list_runs, show_run, write_jsonl

__all__ = [
    "cmd_bench",
    "cmd_doctor",
    "cmd_executor",
    "cmd_mcp",
    "cmd_run",
    "cmd_trace",
    "cmd_voice",
]


def _err(message: str) -> None:
    print(f"anydive: {message}", file=sys.stderr)


def _config() -> Config | None:
    try:
        return load_config()
    except ConfigError as exc:
        _err(str(exc))
        return None


# --- doctor -----------------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> int:
    """Run the checks; exit 1 when any fails."""
    checks = run_checks(target=args.target, executor_url=args.executor_url)
    if args.json:
        print(json.dumps([c.as_dict() for c in checks], indent=2))
    else:
        print(render(checks, color=sys.stdout.isatty()))
    failed = [c for c in checks if c.status is Status.FAIL]
    if not args.json:
        print(f"\n{len(failed)} failed" if failed else "\nall required checks passed")
    return codes.FAILED if failed else codes.OK


# --- executor ---------------------------------------------------------------------------------


def cmd_executor(args: argparse.Namespace) -> int:
    """start, stop or status of a local executor."""
    cfg = _config()
    if cfg is None:
        return codes.USAGE
    if args.action == "status":
        return _executor_status(cfg, args)
    if args.action == "stop":
        stopped = lifecycle.stop(cfg, args.target)
        print(
            f"stopped {args.target} executor (pid {stopped.pid})"
            if stopped
            else f"no {args.target} executor started by anydive"
        )
        return codes.OK
    binary = find_binary("anydive-executor", args.executor_bin)
    if binary is None:
        _err("anydive-executor not found: run `make build` or set ANYDIVE_EXECUTOR_BIN")
        return codes.USAGE
    opts: dict[str, str] = {}
    for item in args.target_opt:
        key, sep, value = item.partition("=")
        if not sep or not key:
            _err(f"--target-opt wants KEY=VALUE, got {item!r}")
            return codes.USAGE
        opts[key] = value
    if args.target == "browser":
        opts.setdefault("headless", "false" if args.headed else "true")
        named = chrome_from_env()
        if named is not None and "chrome" not in opts:
            if not Path(named[1]).is_file():
                _err(f"{named[0]} is {named[1]}, which is not a file; fix or unset it")
                return codes.USAGE
            opts["chrome"] = named[1]
    try:
        started = lifecycle.start(cfg, args.target, binary, port=args.port, target_opts=opts)
    except RuntimeError as exc:
        _err(str(exc))
        return codes.EXECUTOR
    print(f"started {args.target} executor: {started.url} (pid {started.pid}, log {started.log})")
    return codes.OK


def _executor_status(cfg: Config, args: argparse.Namespace) -> int:
    started = lifecycle.read_state(cfg, args.target)
    url = lifecycle.executor_url_for(cfg, args.target)
    found = asyncio.run(lifecycle.probe(url, cfg.executor_token))
    data: dict[str, Any] = found.as_dict() | {
        "started_by_anydive": started is not None,
        "pid": started.pid if started else None,
        "log": started.log if started else None,
    }
    if args.json:
        print(json.dumps(data, indent=2))
    elif not found.reachable:
        print(f"{args.target}: no executor at {url}")
    else:
        state = "busy" if found.busy else f"target {found.target}, {found.executor_version}"
        pid = f", pid {started.pid}" if started else ""
        print(f"{args.target}: running at {url} ({state}{pid})")
    return codes.OK if found.reachable else codes.EXECUTOR


# --- run --------------------------------------------------------------------------------------


def _approver(args: argparse.Namespace) -> Approver | None:
    mode = args.approve
    if mode == "auto":
        mode = "terminal" if args.target == "browser" else "overlay"
    if mode != "terminal":
        return None
    return TerminalApprover() if sys.stdin.isatty() else NoTerminalApprover()


def cmd_run(args: argparse.Namespace) -> int:
    """Run one task with live output."""
    cfg = _config()
    if cfg is None:
        return codes.USAGE
    try:
        assertions = [parse_assertion(a) for a in args.assertions]
    except BadAssertion as exc:
        _err(str(exc))
        return codes.USAGE
    if not cfg.anthropic_api_key and not (args.model or "").startswith(("openrouter:", "openai:")):
        _err("ANTHROPIC_API_KEY is not set (try --env-file ~/.anydive/env); see anydive doctor")
        return codes.USAGE
    req = RunRequest(
        instruction=args.instruction,
        target=args.target,
        model=args.model,
        policy=args.policy,
        record=args.record,
        assertions=assertions,
        start_url=args.start_url,
        executor_url=args.executor_url,
        budgets=Budgets(args.max_steps, args.max_minutes, args.max_cost),
        interactive=args.approve != "none",
        run_id=args.run_id,
    )
    printer = None if args.quiet else LivePrinter()
    listeners: list[Listener] = [printer] if printer else []
    if printer:
        print(f"run on {args.target} (Ctrl-C stops)", file=sys.stderr)
        if args.record:
            print("--record: frames are stored; live steps are not shown", file=sys.stderr)
    try:
        outcome = asyncio.run(execute(cfg, req, listeners=listeners, approver=_approver(args)))
    except (FileNotFoundError, PolicyUnavailable, ValueError) as exc:
        _err(str(exc))
        return codes.USAGE
    _print_outcome(outcome, as_json=args.json)
    return codes.for_outcome(outcome.outcome)


def _print_outcome(outcome: RunOutcome, *, as_json: bool) -> None:
    data = summary(outcome) | {
        "checks": [{"verdict": str(c.verdict), "detail": c.detail} for c in outcome.checks]
    }
    if as_json:
        print(json.dumps(data, indent=2))
        return
    m = outcome.metrics
    gap = f"{outcome.burst_gap_ms:.0f} ms" if outcome.burst_gap_ms is not None else "n/a"
    print(f"\n{outcome.outcome}: {outcome.reason}")
    print(f"run {outcome.run_id}: {outcome.steps} steps, ${m.cost_usd:.4f}, burst gap {gap}")
    for check in outcome.checks:
        print(f"  check {check.verdict}: {check.detail}")
    if outcome.error:
        print(f"error: {outcome.error}")
    print(f"trace: anydive trace show {outcome.run_id}")


# --- trace ------------------------------------------------------------------------------------


def cmd_trace(args: argparse.Namespace) -> int:
    """list, show or export traces through A-8's ``anydive.trace`` API."""
    cfg = _config()
    if cfg is None:
        return codes.USAGE
    try:
        if args.trace_cmd == "list":
            return _list(cfg.home, args.limit, as_json=args.json)
        if args.trace_cmd == "show":
            summary = show_run(args.run, cfg.home, redact=not args.no_redact)
            if args.json:
                print(json.dumps(summary.to_dict(), indent=2, default=str))
            else:
                print(summary.to_text())
            return codes.OK
        redact = not args.no_redact
        if args.html:
            page = export_html(args.run, cfg.home, redact=redact)
            if args.output:
                args.output.write_text(page, encoding="utf-8")
                print(f"wrote {args.output}", file=sys.stderr)
            else:
                sys.stdout.write(page)
            return codes.OK
        if args.output:
            count = write_jsonl(args.run, args.output, cfg.home, redact=redact)
            print(f"wrote {count} rows to {args.output}", file=sys.stderr)
        else:
            write_jsonl(args.run, sys.stdout, cfg.home, redact=redact)
    except TraceError as exc:  # TraceNotFound included
        _err(str(exc))
        return codes.USAGE
    return codes.OK


def _list(home: Path, limit: int, *, as_json: bool) -> int:
    runs = list_runs(home, limit=limit)
    if as_json:
        print(json.dumps([dataclasses.asdict(r) for r in runs], indent=2))
        return codes.OK
    if not runs:
        print("no runs yet", file=sys.stderr)
    for r in runs:
        print(f"{r.run_id:<28} {r.outcome or '?':<10} {r.target or '?':<8} {r.started_at or ''}")
    return codes.OK


# --- pass-throughs ----------------------------------------------------------------------------


def _rest(values: list[str]) -> list[str]:
    """Arguments for a wrapped tool, without the ``--`` separator."""
    return values[1:] if values[:1] == ["--"] else list(values)


def cmd_bench(args: argparse.Namespace) -> int:
    """Hand the arguments to ``anydive_bench``."""
    bench_dir = find_bench_dir()
    if bench_dir is None:
        _err("the bench is not installed: run from a checkout, or set ANYDIVE_BENCH_DIR")
        return codes.USAGE
    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    try:
        bench = importlib.import_module("anydive_bench.__main__")
    except ImportError as exc:  # a dependency missing from this install
        _err(
            f"the bench cannot start: {exc}. Reinstall with `uv tool install --editable ./brain` "
            "from a current checkout"
        )
        return codes.USAGE
    bench_args = _rest(args.bench_args) or ["--help"]
    try:
        return int(bench.main(bench_args))
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else codes.USAGE


def cmd_voice(args: argparse.Namespace) -> int:
    """Hand the arguments to ``anydive.voice.live``."""
    from anydive.voice import live

    try:
        return int(live.main(_rest(args.voice_args)))
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else codes.USAGE


def cmd_mcp(args: argparse.Namespace) -> int:
    """Serve MCP on stdio until stdin closes."""
    try:
        server = importlib.import_module("anydive.mcp.server")
    except ImportError as exc:
        _err(f"the MCP server is not installed: {exc}")
        return codes.USAGE
    cfg = _config()
    if cfg is None:
        return codes.USAGE
    asyncio.run(server.serve_stdio(cfg, default_target=args.target))
    return codes.OK
