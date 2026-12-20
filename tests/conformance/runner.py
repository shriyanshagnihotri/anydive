"""Conformance kit runner (A-1.5): checks an executor against C-1 to C-3.

Two ways to point it at an executor:

  --executor-cmd TEMPLATE   start a fresh executor per scenario. Placeholders: {addr} (host:port),
                            {host}, {port}, {script} (FakeScreen JSON file for the scenario).
                            Every scenario runs, including scripted ones.
  --executor-url URL        use an executor that is already running. Only portable scenarios
                            (no screen script) run; the rest are reported as skipped.

--expect-break NAME turns the run into a negative test: it passes only when every scenario that
declares `breaks: [NAME]` fails. tests/conformance/run.sh uses it against the mock executor.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import socket
import sys
import tempfile
import time
from pathlib import Path

from mockbrain.scenario import Report, Scenario, load, replay

HERE = Path(__file__).resolve().parent
RESULT_CODES = (
    "stale_frame",
    "superseded",
    "takeover",
    "batch_halted",
    "duplicate_id",
    "out_of_bounds",
    "not_allowed",
    "unsupported",
    "permission_missing",
    "timeout",
    "target_error",
    "withdrawn",
)
REQUIRED_COVERAGE = (
    *(f"rule-{i}" for i in range(1, 6)),
    *(f"code:{c}" for c in RESULT_CODES),
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


async def wait_port(port: int, proc: asyncio.subprocess.Process, within: float) -> None:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if proc.returncode is not None:
            raise RuntimeError(f"executor exited with status {proc.returncode} before listening")
        try:
            _, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            await w.wait_closed()
            return
        except OSError:
            await asyncio.sleep(0.02)
    raise RuntimeError(f"executor did not listen on port {port} within {within}s")


async def run_with_cmd(
    sc: Scenario, template: str, workdir: Path, record: Path | None, app: str | None = None
) -> Report:
    port = free_port()
    script = workdir / f"{sc.name}.screen.json"
    script.write_text(json.dumps(sc.screen or {}), encoding="utf-8")
    argv = shlex.split(
        template.format(addr=f"127.0.0.1:{port}", host="127.0.0.1", port=port, script=script)
    )
    log = (workdir / f"{sc.name}.executor.log").open("w", encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(*argv, stdout=log, stderr=log)
    try:
        await wait_port(port, proc, 10.0)
        url = f"ws://127.0.0.1:{port}/v0/session"
        return await run_with_url(sc, url, record, app)
    except RuntimeError as e:
        return Report(sc, False, f"{e} (log: {log.name})", 0.0, ())
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        log.close()


async def run_with_url(
    sc: Scenario, url: str, record: Path | None, app: str | None = None
) -> Report:
    if record is None:
        return await replay(sc, url, target_app=app)
    with (record / f"{sc.name}.jsonl").open("w", encoding="utf-8") as f:
        return await replay(sc, url, record=f, target_app=app)


def collect(paths: list[str]) -> list[Scenario]:
    files: list[Path] = []
    for p in paths or [str(HERE / "scenarios")]:
        path = Path(p)
        files += sorted(path.glob("*.yaml")) if path.is_dir() else [path]
    scenarios = [load(f) for f in files]
    names = [s.name for s in scenarios]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise SystemExit(f"duplicate scenario names: {sorted(dup)}")
    return scenarios


async def run_all(args: argparse.Namespace, scenarios: list[Scenario]) -> list[Report | None]:
    sem = asyncio.Semaphore(args.jobs)
    record = Path(args.record_dir) if args.record_dir else None
    if record:
        record.mkdir(parents=True, exist_ok=True)

    async def one(sc: Scenario, workdir: Path) -> Report | None:
        async with sem:
            if args.target_app and (sc.desktop or not sc.portable):
                return None
            if args.executor_cmd:
                return await run_with_cmd(sc, args.executor_cmd, workdir, record, args.target_app)
            if not sc.portable:
                return None
            return await run_with_url(sc, args.executor_url, record, args.target_app)

    with tempfile.TemporaryDirectory(prefix="anydive-conformance-") as tmp:
        jobs = 1 if args.executor_url else args.jobs
        sem = asyncio.Semaphore(jobs)
        return list(await asyncio.gather(*(one(s, Path(tmp)) for s in scenarios)))


def report(
    args: argparse.Namespace, scenarios: list[Scenario], reports: list[Report | None]
) -> int:
    failed = [r for r in reports if r is not None and not r.passed]
    skipped = [s for s, r in zip(scenarios, reports, strict=True) if r is None]
    if args.expect_break:
        return expect_break(args.expect_break, scenarios, reports)
    for r in reports:
        if r is None:
            continue
        if not r.passed or not args.quiet:
            mark = "PASS" if r.passed else "FAIL"
            covers = ", ".join(r.scenario.covers)
            print(f"{mark} {r.scenario.name:<34} [{covers}] {r.seconds:.2f}s")
        if not r.passed:
            print(f"     {r.failure}")
    for s in skipped:
        why = "needs a scripted executor (--executor-cmd)"
        if args.target_app and s.portable and s.desktop:
            why = f"not desktop-safe: {s.desktop}"
        print(f"SKIP {s.name:<34} {why}")
    covered = {c for s in scenarios for c in s.covers}
    # coverage is a property of the whole set: only check it when running the default set
    missing = [] if args.scenarios else [c for c in REQUIRED_COVERAGE if c not in covered]
    if missing:
        print(f"coverage: no scenario covers {', '.join(missing)}")
    ran = len(reports) - len(skipped)
    print(f"conformance: {ran - len(failed)}/{ran} passed, {len(skipped)} skipped")
    return 1 if failed or missing else 0


def expect_break(name: str, scenarios: list[Scenario], reports: list[Report | None]) -> int:
    """Negative test: every scenario declaring this break must fail."""
    targets = [(s, r) for s, r in zip(scenarios, reports, strict=True) if name in s.breaks]
    if not targets:
        print(f"break {name}: no scenario declares it in breaks:")
        return 1
    missed = [s.name for s, r in targets if r is None or r.passed]
    if missed:
        print(
            f"break {name}: NOT caught; these scenarios passed against the broken executor: "
            f"{', '.join(missed)}"
        )
        return 1
    first = next(r for _, r in targets if r is not None)
    print(f"break {name:<22} caught by {', '.join(s.name for s, _ in targets)}")
    print(f"     e.g. {first.scenario.name}: {first.failure}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--executor-cmd", help="command template that starts an executor")
    target.add_argument("--executor-url", help="URL of a running executor")
    ap.add_argument("scenarios", nargs="*", help="scenario files or dirs (default: scenarios/)")
    ap.add_argument("-j", "--jobs", type=int, default=8, help="parallel scenarios (cmd mode)")
    ap.add_argument("--expect-break", help="pass only if every scenario declaring this break fails")
    ap.add_argument("--record-dir", help="write each scenario's traffic as JSON lines here")
    ap.add_argument("-q", "--quiet", action="store_true", help="print failures only")
    ap.add_argument(
        "--target-app",
        help="desktop mode: keep every click and quiet check inside this app's window "
        "(open a scratch document in it first); skips scenarios marked desktop:",
    )
    args = ap.parse_args()
    scenarios = collect(args.scenarios)
    reports = asyncio.run(run_all(args, scenarios))
    return report(args, scenarios, reports)


if __name__ == "__main__":
    sys.exit(main())
