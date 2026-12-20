"""Command line: ``python -m anydive_bench {run,report,regress,record,validate}``.

Run from ``bench/`` with the brain's environment::

    uv run --project ../brain --frozen python -m anydive_bench run --suite full \\
        --driver mock --models mock:steady,mock:flaky --repeat 2 --out out/mock
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

from anydive_bench import regress
from anydive_bench.drivers.base import AgentDriver
from anydive_bench.drivers.live import LiveDriver, LiveDriverUnavailable, load_entry
from anydive_bench.drivers.mock import MockDriver
from anydive_bench.drivers.mock_executor import ExecutorError, build_mock_executor
from anydive_bench.drivers.replay import RECORDED_DIR, ReplayDriver
from anydive_bench.fixture_server import FixtureServer
from anydive_bench.prices import DEFAULT_PRICES, load_prices
from anydive_bench.report import verdict_lines, write_report
from anydive_bench.runner import (
    CommandExecutor,
    ExecutorProvider,
    FixedExecutor,
    NoExecutor,
    RunPlan,
    RunRecord,
    load_records,
    run_suite,
    summary_line,
)
from anydive_bench.tasks import BENCH_DIR, TaskError, load_suite, resolve_suite

SMOKE_SUITE = "smoke"
REPLAY_MODEL = "replay"


def _progress(rec: RunRecord, done: int, total: int) -> None:
    mark = "pass" if rec.success else "FAIL"
    extra = f"  ({rec.error})" if rec.error else ""
    print(f"[{done}/{total}] {mark} {rec.run_id} {rec.outcome}{extra}", flush=True)


@contextlib.contextmanager
def _mock_binary(path: str | None) -> Iterator[Path]:
    if path:
        yield Path(path)
        return
    with tempfile.TemporaryDirectory(prefix="anydive-bench-") as d:
        yield build_mock_executor(Path(d))


def _driver(args: argparse.Namespace, binary: Path | None) -> AgentDriver:
    if args.driver == "live":
        return LiveDriver(load_entry())
    assert binary is not None
    if args.driver == "replay":
        return ReplayDriver(binary, Path(args.recorded))
    return MockDriver(binary)


def _executors(args: argparse.Namespace) -> ExecutorProvider:
    if args.driver != "live":
        return NoExecutor()
    if args.executor_cmd:
        return CommandExecutor(args.executor_cmd)
    if args.executor_url:
        return FixedExecutor(args.executor_url)
    raise SystemExit("--driver live needs --executor-url or --executor-cmd")


def _models(args: argparse.Namespace) -> tuple[str, ...]:
    if args.driver == "replay":
        return (REPLAY_MODEL,)
    models = tuple(m.strip() for m in args.models.split(",") if m.strip())
    if not models:
        raise SystemExit("--models is empty")
    return models


async def _run(args: argparse.Namespace, binary: Path | None) -> list[RunRecord]:
    suite = load_suite(resolve_suite(args.suite))
    repeats = args.repeat or suite.repeats
    jobs = args.jobs
    if args.driver == "live" and args.executor_url and not args.executor_cmd:
        jobs = 1  # one brain per executor session (C-1)
    with FixtureServer(host=args.fixture_bind, public_host=args.fixture_public_host) as fx:
        plan = RunPlan(
            suite=suite,
            models=_models(args),
            repeats=repeats,
            out_dir=Path(args.out),
            base_url=fx.base_url,
            jobs=jobs,
            allow_commands=args.allow_commands,
            local_base_url=fx.local_url,
            label=args.label,
            extra_meta={"base_url": fx.base_url},
        )
        return await run_suite(
            plan, _driver(args, binary), _executors(args), None if args.quiet else _progress
        )


def cmd_run(args: argparse.Namespace) -> int:
    """Run a suite, then write the report."""
    regress.clean_dir(Path(args.out))
    if args.driver == "live":
        try:
            load_entry()
        except LiveDriverUnavailable as exc:
            print(f"live driver unavailable: {exc}", file=sys.stderr)
            return 2
        records = asyncio.run(_run(args, None))
    else:
        with _mock_binary(args.mock_executor) as binary:
            records = asyncio.run(_run(args, binary))
    print(summary_line(records))
    report = write_report(Path(args.out), load_prices(Path(args.prices)))
    for line in verdict_lines(report):
        print(line)
    print(f"report: {Path(args.out) / 'report.md'} and report.html")
    expected = set(getattr(args, "expect_pass", None) or ())
    failed = [r.run_id for r in records if r.model in expected and not r.success]
    for run_id in failed:
        print(f"expected to pass: {run_id}", file=sys.stderr)
    return 1 if failed else 0


def cmd_report(args: argparse.Namespace) -> int:
    """Rebuild the report from an output directory."""
    report = write_report(Path(args.out), load_prices(Path(args.prices)))
    for line in verdict_lines(report):
        print(line)
    return 0


def _current(out: Path, records: Sequence[RunRecord]) -> dict[str, dict[str, object]]:
    return {r.task_id: regress.summarize_run(out, r) for r in records}


def cmd_regress(args: argparse.Namespace) -> int:
    """Replay the recorded smoke runs and compare them with the baseline."""
    args.driver, args.repeat, args.models = "replay", 1, REPLAY_MODEL
    cmd_run(args)
    out = Path(args.out)
    records = load_records(out)
    current = _current(out, records)
    baseline_path = Path(args.recorded) / "baseline.json"
    if args.update_baseline:
        regress.write_baseline(baseline_path, current)
        print(f"baseline written: {baseline_path}")
        return 0
    problems = regress.compare(regress.load_baseline(baseline_path), current)
    for p in problems:
        print(f"REGRESSION {p}")
    print("regression: ok" if not problems else f"regression: {len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_record(args: argparse.Namespace) -> int:
    """Run a suite and keep the first passing trace per task as its recording."""
    cmd_run(args)
    out = Path(args.out)
    records = load_records(out)
    meta_base = _base_url(out)
    saved = regress.record_runs(out, records, meta_base, Path(args.recorded))
    print(f"recorded {len(saved)} task(s) into {args.recorded}: {', '.join(saved)}")
    missing = sorted({r.task_id for r in records} - set(saved))
    if missing:
        print(f"no passing run for: {', '.join(missing)}", file=sys.stderr)
        return 1
    return 0


def _base_url(out: Path) -> str:
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    return str(meta["base_url"])


def cmd_validate(args: argparse.Namespace) -> int:
    """Load every suite (schema + semantic checks)."""
    names = args.suites or [p.stem for p in sorted((BENCH_DIR / "suites").glob("*.yaml"))]
    for name in names:
        suite = load_suite(resolve_suite(name))
        print(f"{name}: {len(suite.tasks)} tasks, repeats {suite.repeats}")
    return 0


def _run_options(p: argparse.ArgumentParser, *, driver: bool = True) -> None:
    p.add_argument("--suite", default="smoke", help="suite name in suites/ or a suite file")
    if driver:
        p.add_argument("--driver", choices=("mock", "replay", "live"), default="mock")
        p.add_argument(
            "--models",
            default="mock:steady",
            help="comma-separated provider:model refs (mock:steady, mock:flaky, "
            "anthropic:claude-sonnet-5-5, ...)",
        )
        p.add_argument("--repeat", type=int, default=0, help="repeats (default: the suite's)")
    p.add_argument("--jobs", type=int, default=4, help="runs in parallel")
    p.add_argument("--out", default="out/latest", help="output directory (replaced)")
    p.add_argument("--prices", default=str(DEFAULT_PRICES))
    p.add_argument("--recorded", default=str(RECORDED_DIR))
    p.add_argument("--mock-executor", help="prebuilt mocks/executor binary (default: go build)")
    p.add_argument("--executor-url", help="live: one running executor, runs go one at a time")
    p.add_argument(
        "--executor-cmd",
        help="live: command starting one executor per run; {port} and {addr} are "
        "replaced, e.g. 'docker run --rm -p 127.0.0.1:{port}:7878 IMAGE'",
    )
    p.add_argument(
        "--fixture-bind", default="127.0.0.1", help="address the fixture server listens on"
    )
    p.add_argument(
        "--fixture-public-host",
        help="host name the agent's browser uses for the fixture server, e.g. host.docker.internal",
    )
    p.add_argument(
        "--allow-commands",
        action="store_true",
        help="run 'command' setup/teardown steps (macOS tasks)",
    )
    p.add_argument("--label", default="")
    p.add_argument(
        "--expect-pass",
        action="append",
        metavar="MODEL",
        help="exit 1 if any run of MODEL fails (repeatable), e.g. mock:steady",
    )
    p.add_argument("--quiet", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    """The argument parser."""
    ap = argparse.ArgumentParser(prog="anydive_bench", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run a suite and write the report")
    _run_options(p)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("report", help="rebuild report.md/report.html from an output directory")
    p.add_argument("out")
    p.add_argument("--prices", default=str(DEFAULT_PRICES))
    p.set_defaults(func=cmd_report)
    p = sub.add_parser("regress", help="replay recorded runs and compare with the baseline")
    _run_options(p, driver=False)
    p.add_argument("--update-baseline", action="store_true")
    p.set_defaults(func=cmd_regress, suite=SMOKE_SUITE)
    p = sub.add_parser("record", help="run a suite and store passing traces as recordings")
    _run_options(p)
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("validate", help="load and check suites and tasks")
    p.add_argument("suites", nargs="*")
    p.set_defaults(func=cmd_validate)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    args = build_parser().parse_args(argv)
    try:
        code: int = args.func(args)
    except (TaskError, ExecutorError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
