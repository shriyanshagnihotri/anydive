"""Mock driver: plays a task's ``mock`` plan against a fresh mock executor (ADR-0008).

It stands in for the loop so the whole bench runs in CI without a model. Mock "models" vary the
simulated think time and inject faults from a seeded RNG, so reports have real spread and the
two-model comparison path is exercised. Numbers from it measure the harness, not AnyDive.

The mock world: when the plan succeeds, the task's ``mock.effects`` happen (files written, state
posted to the fixture server), and the screen shows ``mock.screen_text``. Screen assertions
(``text_visible``, ``element_state``, ``url_is``) are judged by this driver from that world and
written as ``check`` rows, as A-8's oracles will do for live runs.
"""

from __future__ import annotations

import json
import random
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from anydive_bench import __version__
from anydive_bench.drivers.base import RunOutput, RunRequest, TraceWriter
from anydive_bench.drivers.mock_executor import mock_executor
from anydive_bench.drivers.playback import (
    Fault,
    PlannedBatch,
    Playback,
    PlayResult,
    fake_screen,
    play,
)
from anydive_bench.metrics import canonical_assertion

SCREEN_KINDS = frozenset({"text_visible", "element_state", "url_is"})


@dataclass(frozen=True, slots=True)
class MockProfile:
    """How a mock model behaves: think-time scale and jitter, injected fault rate, input speed."""

    think_scale: float
    think_sigma: float
    fault_rate: float
    command_ms: int


PROFILES: Mapping[str, MockProfile] = {
    "mock:steady": MockProfile(think_scale=1.0, think_sigma=0.12, fault_rate=0.0, command_ms=35),
    "mock:flaky": MockProfile(think_scale=1.35, think_sigma=0.35, fault_rate=0.2, command_ms=45),
}


def plan_from_task(mock: Mapping[str, Any], model: str, rng: random.Random) -> Playback:
    """Build a playback from a task's mock block for one mock model."""
    profile = PROFILES[model]
    provider, _, name = model.partition(":")
    batches = tuple(
        PlannedBatch(
            commands=tuple(b["commands"]),
            think_ms=b.get("think_ms", 900)
            * profile.think_scale
            * rng.lognormvariate(0, profile.think_sigma),
            tokens_in=b.get("tokens", {}).get("in", 0),
            tokens_cached=b.get("tokens", {}).get("cached", 0),
            tokens_out=b.get("tokens", {}).get("out", 0),
            when=b.get("when", "always"),
            provider=provider,
            model=name,
        )
        for b in mock["plan"]
    )
    faults = [
        Fault(f["batch"], f["command"], f["op"], f.get("code", "target_error"), f.get("ms", 0))
        for f in mock.get("faults", ())
    ]
    if rng.random() < profile.fault_rate:
        extra = _random_fault(batches, faults, rng)
        if extra is not None:
            faults.append(extra)
    return Playback(
        batches=batches,
        faults=tuple(faults),
        screen_text=mock.get("screen_text", ""),
        command_ms=profile.command_ms,
    )


def _random_fault(
    batches: Sequence[PlannedBatch], taken: Sequence[Fault], rng: random.Random
) -> Fault | None:
    """A failure on an input command that the plan did not expect (no recovery planned)."""
    used = {(f.batch, f.command) for f in taken}
    spots = [
        (bi, ci)
        for bi, b in enumerate(batches)
        if b.when == "always"
        for ci, c in enumerate(b.commands)
        if c["type"] != "stop" and (bi, ci) not in used
    ]
    if not spots:
        return None
    bi, ci = rng.choice(spots)
    return Fault(bi, ci, "fail", "target_error")


def screen_verdict(assertion: Mapping[str, Any], result: PlayResult) -> str:
    """Mock-world verdict for a screen assertion."""
    if not result.plan_ok:
        return "fail"
    if assertion["kind"] == "text_visible":
        return "pass" if str(assertion["text"]).lower() in result.screen_text.lower() else "fail"
    return "pass"


def apply_effects(effects: Mapping[str, Any], base_url: str, run_id: str) -> None:
    """Make the mock world's effects real: files on disk, state on the fixture server."""
    for path, content in effects.get("files", {}).items():
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    for key, value in effects.get("state", {}).items():
        url = f"{base_url}/api/state/{run_id}/{key}"
        if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise ValueError(f"mock effects only go to the loopback fixture server, not {url}")
        req = urllib.request.Request(  # noqa: S310 - loopback only, checked above
            url,
            data=json.dumps(value).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5):  # noqa: S310
            pass


async def write_run_row(
    trace: TraceWriter, target: str, outcome: str, started: str, finished: str | None = None
) -> None:
    """The C-7 runs row (written at start and again at finish)."""
    await trace.row(
        "run",
        {
            "run_id": trace.run_id,
            "started_at": started,
            "finished_at": finished,
            "target": target,
            "policy_hash": "none",
            "config_hash": "bench",
            "outcome": outcome,
            "version": __version__,
        },
    )


async def finish_mock_run(
    req: RunRequest,
    trace: TraceWriter,
    result: PlayResult,
    effects: Mapping[str, Any],
    started: str,
) -> RunOutput:
    """Shared ending for mock and replay runs: effects, check rows, final run row."""
    if result.plan_ok:
        apply_effects(effects, req.base_url, req.run_id)
    for i, a in enumerate(req.task.assertions):
        if a["kind"] in SCREEN_KINDS:
            now = trace.now_us()
            await trace.row(
                "check",
                {
                    "check_id": f"k-{i:02d}",
                    "assertion_json": canonical_assertion(a),
                    "kind": a["kind"],
                    "started_us": now,
                    "finished_us": now,
                    "verdict": screen_verdict(a, result),
                    "evidence_ref": "readback:c-inspect",
                },
            )
    outcome = "success" if result.plan_ok else "failure"
    await write_run_row(
        trace, f"mock-{req.task.target}", outcome, started, datetime.now(UTC).isoformat()
    )
    return RunOutput(outcome=outcome, detail=f"{result.batches_run} batches")


class MockDriver:
    """Drives the mock executor from task plans."""

    name = "mock"

    def __init__(self, binary: Path) -> None:
        self._binary = binary

    async def run(self, request: RunRequest) -> RunOutput:
        """Play the task's mock plan; one mock executor process per run."""
        if request.model not in PROFILES:
            return RunOutput(
                "error", error=f"mock driver knows {sorted(PROFILES)}, not {request.model}"
            )
        mock = request.task.mock
        if mock is None:
            return RunOutput("error", error=f"task {request.task.id} has no mock plan")
        rng = random.Random(request.seed)  # noqa: S311 - simulation, not security
        pb = plan_from_task(mock, request.model, rng)
        trace = TraceWriter(request.trace_path, request.run_id)
        started = datetime.now(UTC).isoformat()
        try:
            await write_run_row(trace, f"mock-{request.task.target}", "running", started)
            async with mock_executor(self._binary, fake_screen(pb), request.workdir) as url:
                result = await play(pb, url, trace, request.task.instruction)
            return await finish_mock_run(request, trace, result, mock.get("effects", {}), started)
        finally:
            trace.close()
