"""Replay driver (A-9.6): re-run recorded model output against the mock executor.

A recording is a C-7 JSON-lines trace of an earlier run with ``{tmp}``, ``{base_url}`` and
``{run_id}`` put back in place of the run's values (``anydive_bench record``). Replay rebuilds one
batch per recorded model call, with its think time (``first_action_us - started_us``), tokens,
provider and model, and re-injects recorded target failures, so a regression in the bench, the
mocks or the metrics shows up as a changed number. A batch that follows a halted batch is a
recovery batch. The world (effects, screen text) comes from the task's ``mock`` block.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from anydive_bench.drivers.base import RunOutput, RunRequest, TraceWriter
from anydive_bench.drivers.mock import finish_mock_run, write_run_row
from anydive_bench.drivers.mock_executor import mock_executor
from anydive_bench.drivers.playback import Fault, PlannedBatch, Playback, fake_screen, play
from anydive_bench.tasks import BENCH_DIR, expand
from anydive_bench.trace import Trace, parse_events

RECORDED_DIR = BENCH_DIR / "fixtures" / "recorded"
REPLAYED_FAILURES = frozenset({"target_error", "permission_missing"})


def plan_from_trace(trace: Trace, values: Mapping[str, str], screen_text: str = "") -> Playback:
    """Rebuild a playback from a recorded trace."""
    results = {r.id: r for r in trace.results}
    batches: list[PlannedBatch] = []
    faults: list[Fault] = []
    prev_halted = False
    for call in sorted(trace.model_calls, key=lambda c: c.started_us):
        cmds = [c for c in trace.commands if c.call_id == call.call_id]
        if not cmds:
            continue
        bi = len(batches)
        halted = False
        for ci, c in enumerate(cmds):
            r = results.get(c.id)
            if r is not None and str(r.status) != "succeeded":
                halted = True
                if r.error_code is not None and str(r.error_code) in REPLAYED_FAILURES:
                    faults.append(Fault(bi, ci, "fail", str(r.error_code)))
        think_us = (call.first_action_us or call.started_us) - call.started_us
        batches.append(
            PlannedBatch(
                commands=tuple(
                    {"type": str(c.type), "args": expand(json.loads(c.args_json), values)}
                    for c in cmds
                ),
                think_ms=think_us / 1000,
                tokens_in=call.input_tokens or 0,
                tokens_cached=call.cached_tokens or 0,
                tokens_out=call.output_tokens or 0,
                when="after_halt" if prev_halted else "always",
                provider=call.provider,
                model=call.model,
            )
        )
        prev_halted = halted
    if not batches:
        raise ValueError("recording has no model calls with commands")
    return Playback(batches=tuple(batches), faults=tuple(faults), screen_text=screen_text)


def recording_path(task_id: str, recorded_dir: Path = RECORDED_DIR) -> Path:
    """Where the recording for a task lives."""
    return recorded_dir / f"{task_id}.jsonl"


class ReplayDriver:
    """Replays recordings from ``fixtures/recorded`` (or another directory)."""

    name = "replay"

    def __init__(self, binary: Path, recorded_dir: Path = RECORDED_DIR) -> None:
        self._binary = binary
        self._dir = recorded_dir

    async def run(self, request: RunRequest) -> RunOutput:
        """Replay the task's recording. The model argument is ignored: the recording has it."""
        path = recording_path(request.task.id, self._dir)
        if not path.exists():
            return RunOutput("error", error=f"no recording at {path}")
        mock: Mapping[str, Any] = request.task.mock or {}
        # ``{run_id}`` also stands in for the C-7 run_id field, so it is replaced before parsing.
        text = path.read_text(encoding="utf-8").replace("{run_id}", request.run_id)
        pb = plan_from_trace(
            parse_events(text.splitlines()), request.placeholders, mock.get("screen_text", "")
        )
        trace = TraceWriter(request.trace_path, request.run_id)
        started = datetime.now(UTC).isoformat()
        try:
            await write_run_row(trace, f"mock-{request.task.target}", "running", started)
            async with mock_executor(self._binary, fake_screen(pb), request.workdir) as url:
                result = await play(pb, url, trace, request.task.instruction)
            return await finish_mock_run(request, trace, result, mock.get("effects", {}), started)
        finally:
            trace.close()
