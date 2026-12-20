"""Command line: python -m mockbrain [--url URL] [--record FILE] [--no-check] SCENARIO...

Replays each scenario against an already running executor, prints one line per scenario and,
with --record, writes every message in and out as JSON lines. Exit status 1 when a checked
scenario fails. Scripted scenarios (with a screen:) need an executor started with that script;
tests/conformance/run.sh does that for you.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import TextIO

from mockbrain.scenario import load, replay

DEFAULT_URL = "ws://127.0.0.1:7878/v0/session"


async def _main(args: argparse.Namespace, record: TextIO | None) -> int:
    failed = 0
    for path in args.scenarios:
        rep = await replay(load(Path(path)), args.url, record=record, check=not args.no_check)
        status = "PASS" if rep.passed else "FAIL"
        print(f"{status} {rep.scenario.name} ({rep.seconds:.2f}s, {len(rep.results)} results)")
        if not rep.passed:
            failed += 1
            print(f"     {rep.failure}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="mockbrain", description=__doc__.split("\n\n")[0])
    ap.add_argument("scenarios", nargs="+", help="scenario YAML files")
    ap.add_argument("--url", default=os.environ.get("ANYDIVE_EXECUTOR_URL", DEFAULT_URL))
    ap.add_argument("--record", help="write every message as JSON lines to this file")
    ap.add_argument("--no-check", action="store_true", help="replay and record only")
    args = ap.parse_args()
    if not args.record:
        return asyncio.run(_main(args, None))
    with Path(args.record).open("w", encoding="utf-8") as record:
        return asyncio.run(_main(args, record))


if __name__ == "__main__":
    sys.exit(main())
