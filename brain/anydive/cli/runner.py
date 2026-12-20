"""One run for a surface: trace store, policy gate, approvals and live listeners around
``anydive.loop.run_task`` (A-5). Shared by ``anydive run`` and the MCP ``run_task`` tool."""

from __future__ import annotations

import dataclasses
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from anydive.cli.approval import (
    ApprovalAnswer,
    ApprovalRecorder,
    ApprovalRequest,
    Approver,
    ApprovingGate,
)
from anydive.cli.executor import executor_url_for
from anydive.cli.policy import load_gate
from anydive.cli.progress import Listener, TeeSink
from anydive.cli.traces import open_run_sink
from anydive.config import Config
from anydive.interfaces import Assertion, Gate, Judge, Provider, TraceSink, VoiceFront
from anydive.loop import Budgets, RunOutcome, run_task
from anydive.proto import TraceEvent, TraceKind

__all__ = ["RunRequest", "execute", "new_run_id"]


@dataclass(frozen=True, slots=True)
class RunRequest:
    """Everything a surface passes for one run."""

    instruction: str
    target: str = "macos"
    model: str | None = None
    policy: Path | None = None
    record: bool = False
    assertions: Sequence[Assertion] = ()
    start_url: str | None = None
    executor_url: str | None = None
    budgets: Budgets = dataclasses.field(default_factory=Budgets)
    interactive: bool = True
    run_id: str | None = None


def new_run_id() -> str:
    """A fresh run id: sortable by time, unique."""
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


async def execute(
    cfg: Config,
    req: RunRequest,
    *,
    listeners: Sequence[Listener] = (),
    approver: Approver | None = None,
    provider: Provider | None = None,
    judge: Judge | None = None,
    voice: VoiceFront | None = None,
) -> RunOutcome:
    """Run the task and persist its trace. ``approver`` answers ``ask`` (terminal prompt);
    without one, ``ask`` goes to the executor's overlay, or is a deny when not interactive.

    Raises ``FileNotFoundError`` or ``PolicyUnavailable`` for a bad ``--policy``.
    """
    run_id = req.run_id or new_run_id()
    gate: Gate = load_gate(req.policy or cfg.policy_path, interactive=req.interactive)
    store = None
    tee: TraceSink | None = None
    if req.record:
        # run_task installs A-8.2's frame recorder only on the store it creates itself, so a
        # recorded run gets no tee: no live rows, and surface approvals are not echoed as rows
        # (the loop's own gate row still is). See docs/status/a10.md.
        cfg = dataclasses.replace(cfg, record=True)
    else:
        store = open_run_sink(cfg, run_id)
        tee = TeeSink([store], listeners)
    if approver is not None and req.interactive:
        record = _recorder(tee, run_id, time.monotonic_ns()) if tee is not None else None
        gate = ApprovingGate(gate, approver, record=record)
    try:
        return await run_task(
            req.instruction,
            cfg,
            executor_url=executor_url_for(cfg, req.target, req.executor_url),
            model=req.model,
            target=req.target,
            budgets=req.budgets,
            assertions=tuple(req.assertions),
            run_id=run_id,
            trace=tee,
            start_url=req.start_url,
            provider=provider,
            gate=gate,
            judge=judge,
            interactive=req.interactive,
            voice=voice,
        )
    finally:
        if store is not None:
            await store.aclose()


def _recorder(tee: TraceSink, run_id: str, t0_ns: int) -> ApprovalRecorder:
    """Write approvals answered by the surface as C-7 ``approvals`` rows (times from ``t0``)."""

    async def record(req: ApprovalRequest, answer: ApprovalAnswer, asked: int, done: int) -> None:
        base = t0_ns // 1000
        row = {
            "command_id": req.command_id,
            "class": req.action_class or "policy",
            "requested_us": max(0, asked - base),
            "decided_us": max(0, done - base),
            "decision": "allow" if answer.allow else "deny",
            "by": answer.by,
        }
        await tee.write(TraceEvent(run_id=run_id, kind=TraceKind.APPROVAL, row=row))

    return record
