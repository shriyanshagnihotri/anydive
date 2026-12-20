"""The ``anydive`` command (C-10, A-10.1).

    anydive doctor [--target browser]
    anydive executor start|stop|status --target macos|browser
    anydive run "<instruction>" [--target] [--policy] [--record] [--model] [--assert ...]
    anydive trace list | show <run> | export <run>
    anydive bench run [--suite] [--models] [--repeat]
    anydive mcp serve
    anydive voice [...]

Exit codes are in :mod:`anydive.cli.codes`. Keys come from the environment only (C-9); with
``--env-file`` they are read from a ``NAME=value`` file into this process and never printed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from anydive import __version__
from anydive.cli import codes
from anydive.cli.commands import (
    cmd_bench,
    cmd_doctor,
    cmd_executor,
    cmd_mcp,
    cmd_run,
    cmd_trace,
    cmd_voice,
)
from anydive.cli.paths import load_env_file

__all__ = ["build_parser", "main"]

_EPILOG = """exit codes: 0 success, 1 task or check failed, 2 usage or config error,
3 executor unreachable or run error, 4 task impossible, 5 aborted, 130 interrupted"""


def _run_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser(
        "run",
        help="run one task",
        description="Run one task and show each step live. Typed text is never printed.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("instruction", help="what to do, in plain words")
    p.add_argument("--target", default="macos", choices=["macos", "browser"])
    p.add_argument("--policy", type=Path, help="policy file (C-8); default ANYDIVE_POLICY")
    p.add_argument("--record", action="store_true", help="store frames with the trace")
    p.add_argument("--model", help="planner as provider:model, default from anydive.toml")
    p.add_argument(
        "--assert",
        dest="assertions",
        action="append",
        default=[],
        metavar="KIND:VALUE",
        help="check after the run, e.g. 'text_visible:Order confirmed' or "
        '\'element_state:{"selector": "#plan", "state": {"text": "Pro"}}\' (repeatable)',
    )
    p.add_argument("--start-url", help="browser: open this page first")
    p.add_argument("--max-steps", type=int, default=200)
    p.add_argument("--max-minutes", type=float, default=20.0)
    p.add_argument("--max-cost", type=float, default=2.0, help="USD per run")
    p.add_argument("--executor-url", help="default: the executor started for --target")
    p.add_argument("--run-id", help="name the run (default: time and a random suffix)")
    p.add_argument(
        "--approve",
        choices=["auto", "terminal", "overlay", "none"],
        default="auto",
        help="who answers a policy 'ask' (C-8): "
        "terminal = a y/N prompt on this terminal, waiting the policy's approval_timeout_s "
        "(30 s by default); with no terminal (stdin not a TTY) every ask is denied and the "
        "reason says so; "
        "overlay = the executor's approval card (macOS); "
        "none = no one is asked and every ask is denied at once (CI); "
        "auto (default) = terminal for browser, overlay for macos. "
        "No answer in time is always a deny. To let an action through without asking, "
        "preapprove it in the policy (--policy)",
    )
    p.add_argument("--json", action="store_true", help="print the outcome as JSON")
    p.add_argument("-q", "--quiet", action="store_true", help="no live step lines")
    p.set_defaults(func=cmd_run)


def _executor_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser(
        "executor",
        help="start, stop or check a local executor",
        description="Manage a local anydive-executor in the background. Its log is in "
        "$ANYDIVE_HOME/executor/<target>.log. For the browser target, ANYDIVE_CHROME (or "
        "CHROME) names the browser binary and is passed as --target-opt chrome=<path>; an "
        "explicit --target-opt chrome=... wins.",
    )
    p.add_argument("action", choices=["start", "stop", "status"])
    p.add_argument("--target", default="browser", choices=["macos", "browser", "fake"])
    p.add_argument("--port", type=int, help="loopback port (default 7878 macos, 7879 browser)")
    p.add_argument("--headed", action="store_true", help="browser: show the window")
    p.add_argument(
        "--target-opt",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="passed to the executor's --target-opt (repeatable), e.g. chrome=/path/to/chrome",
    )
    p.add_argument("--executor-bin", help="path to anydive-executor")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_executor)


def _trace_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("trace", help="read run traces", description="Read C-7 run traces.")
    tsub = p.add_subparsers(dest="trace_cmd", required=True)
    t = tsub.add_parser("list", help="list runs, newest first")
    t.add_argument("--limit", type=int, default=20)
    t.add_argument("--json", action="store_true")
    t.set_defaults(func=cmd_trace)
    t = tsub.add_parser(
        "show",
        help="summarise a run",
        description="Summarise a run. RUN is an id, a unique id prefix, 'last', a run "
        "directory or a trace file. Redacted unless --no-redact.",
    )
    t.add_argument("run")
    t.add_argument("--json", action="store_true")
    t.add_argument("--no-redact", action="store_true", help="keep typed text and instruction text")
    t.set_defaults(func=cmd_trace)
    t = tsub.add_parser(
        "export",
        help="write a run as JSON lines or HTML",
        description="Write a run as C-7 JSON lines (or one HTML page with --html). RUN is as "
        "for 'show'. Redacted unless --no-redact.",
    )
    t.add_argument("run")
    t.add_argument("--html", action="store_true", help="one self-contained HTML report")
    t.add_argument("--no-redact", action="store_true", help="keep typed text and instruction text")
    t.add_argument("-o", "--output", type=Path, help="file (default stdout)")
    t.set_defaults(func=cmd_trace)


def build_parser() -> argparse.ArgumentParser:
    """The full argument parser."""
    ap = argparse.ArgumentParser(
        prog="anydive",
        description="Operate desktop and browser apps from an instruction.",
        epilog=_EPILOG,
    )
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument(
        "--env-file", type=Path, help="read NAME=value lines (API keys) into this process"
    )
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    p = sub.add_parser(
        "doctor",
        help="check keys, permissions, executor and browser",
        description="Check this machine. Keys are reported by name only.",
    )
    p.add_argument("--target", choices=["macos", "browser"], help="make its checks required")
    p.add_argument("--executor-url")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)
    _executor_parser(sub)
    _run_parser(sub)
    _trace_parser(sub)
    p = sub.add_parser(
        "bench",
        help="run the bench suite (anydive_bench)",
        description="Pass-through to the bench: anydive bench run --suite S --models M "
        "--repeat N. See `anydive bench run --help`.",
        add_help=False,
    )
    p.add_argument("bench_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_bench)
    p = sub.add_parser("mcp", help="MCP server", description="Model Context Protocol server.")
    msub = p.add_subparsers(dest="mcp_cmd", required=True)
    m = msub.add_parser("serve", help="serve the six AnyDive tools on stdio")
    m.add_argument("--target", default="browser", choices=["macos", "browser"])
    m.set_defaults(func=cmd_mcp)
    p = sub.add_parser(
        "voice",
        help="talk to the agent (macOS, push to talk)",
        description="Pass-through to python -m anydive.voice.live.",
        add_help=False,
    )
    p.add_argument("voice_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_voice)
    return ap


_PASSTHROUGH = ("bench", "voice")


def _split_passthrough(argv: list[str]) -> list[str]:
    """Put ``--`` after ``bench`` or ``voice`` so every later argument (even ``--help``) goes
    to the wrapped tool rather than to this parser."""
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] == "--env-file" else 1
    if i < len(argv) and argv[i] in _PASSTHROUGH and argv[i + 1 : i + 2] != ["--"]:
        return [*argv[: i + 1], "--", *argv[i + 1 :]]
    return argv


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``anydive`` command."""
    args_in = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args_in = _split_passthrough(args_in)
    try:
        args = parser.parse_args(args_in)
    except SystemExit as exc:  # --help, --version, or a usage error
        return int(exc.code) if isinstance(exc.code, int) else codes.USAGE
    if args.env_file is not None:
        load_env_file(args.env_file.expanduser())
    try:
        code: int = args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return codes.INTERRUPTED
    return code
