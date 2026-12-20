"""Run one live task against an executor (developer how-to; the user CLI is A-10's ``anydive``).

Keys come from the environment only. Load them in a subshell so they never reach your shell:

    ( set -a; . ~/.anydive/env; set +a; cd brain && \\
      uv run python -m anydive.loop.live --executor-url ws://127.0.0.1:7878/v0/session \\
      --max-steps 8 --max-cost 0.50 "Type hello and press Return" )

Prints the outcome as JSON (no secrets). ``--trace PATH`` writes the C-7 trace as JSON lines.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from anydive.loop.agent import Budgets, RunOutcome
from anydive.loop.run import run_task


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m anydive.loop.live", description=__doc__)
    p.add_argument("instruction")
    p.add_argument("--executor-url", default=None, help="default: ANYDIVE_EXECUTOR_URL / config")
    p.add_argument("--model", default=None, help="provider:model, default from config")
    p.add_argument("--target", default="macos", choices=["macos", "browser"])
    p.add_argument("--start-url", default=None)
    p.add_argument("--max-steps", type=int, default=20)
    p.add_argument("--max-minutes", type=float, default=5.0)
    p.add_argument("--max-cost", type=float, default=0.50, help="USD")
    p.add_argument("--trace", type=Path, default=None)
    p.add_argument("--ci", action="store_true", help="non-interactive: gate 'ask' means deny")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def summary(outcome: RunOutcome) -> dict[str, object]:
    """The outcome as plain JSON-able data."""
    m = outcome.metrics
    return {
        "run_id": outcome.run_id,
        "outcome": str(outcome.outcome),
        "reason": outcome.reason,
        "verified": outcome.verified,
        "steps": outcome.steps,
        "error": outcome.error,
        "burst_gap_ms": outcome.burst_gap_ms,
        "first_action_ms": outcome.first_action_ms,
        "burst_gaps_ms": list(m.burst_gap_ms),
        "actions_per_burst": list(m.actions_per_burst),
        "first_actions_ms": [round(v, 1) for v in m.first_action_ms],
        "stale_rejections": m.stale_rejections,
        "tokens_in": m.tokens_in,
        "tokens_cached": m.tokens_cached,
        "tokens_out": m.tokens_out,
        "cost_usd": m.cost_usd,
        "reconnects": outcome.reconnects,
        "takeovers": outcome.takeovers,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the task; exit 0 on success, 1 otherwise."""
    args = _parse(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    outcome = asyncio.run(
        run_task(
            args.instruction,
            executor_url=args.executor_url,
            model=args.model,
            target=args.target,
            start_url=args.start_url,
            budgets=Budgets(args.max_steps, args.max_minutes, args.max_cost),
            trace_path=args.trace,
            interactive=not args.ci,
        )
    )
    print(json.dumps(summary(outcome), indent=2))
    return 0 if outcome.success else 1


if __name__ == "__main__":
    sys.exit(main())
