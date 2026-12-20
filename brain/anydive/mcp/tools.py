"""The six C-10 MCP tools: run_task, observe, act, assert_state, stop_run, get_trace.

Results are read by a model, so they are short and structured: no raw frames unless asked for
(``observe`` with ``include_image``), typed text only as a length, and every text capped.
MCP runs are non-interactive: an action the policy marks ``ask`` is denied, because a model
must never approve its own actions (C-8). ``act`` passes each command through the same gate.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from anydive.cli.assertions import BadAssertion, assertion_from_mapping
from anydive.cli.executor import executor_url_for
from anydive.cli.policy import PolicyUnavailable, load_gate
from anydive.cli.progress import command_label
from anydive.cli.runner import RunRequest, execute, new_run_id
from anydive.cli.traces import brief, open_run_sink
from anydive.config import Config
from anydive.interfaces import GateContext, GateVerdict, PlannedCommand, Provider
from anydive.loop import Budgets, RunOutcome
from anydive.loop.client import ExecutorClient, ExecutorError
from anydive.mcp.specs import TOOL_SPECS
from anydive.proto import (
    CaptureOptions,
    Command,
    CommandState,
    CommandType,
    ImageFormat,
    InspectArgs,
    InspectKind,
    InstructionSource,
    ReadbackBody,
    TraceEvent,
    TraceKind,
)
from anydive.trace import TraceError, export_events, resolve_run, show_run
from anydive.verify import ReadbackOracle

__all__ = ["Progress", "ToolError", "Tools"]

Progress = Callable[[str], Coroutine[Any, Any, None]]

MAX_TEXT: Final = 4000
MAX_TRACE_CHARS: Final = 24_000
_POINTER: Final = frozenset(
    {CommandType.MOVE, CommandType.CLICK, CommandType.DRAG, CommandType.SCROLL}
)


class ToolError(Exception):
    """A tool could not do what was asked; the message is shown to the model."""


@dataclass(slots=True)
class _Run:
    task: asyncio.Task[RunOutcome]
    target: str
    state: dict[str, Any] = field(default_factory=dict)
    stopped: bool = False


def _cap(text: str, limit: int = MAX_TEXT) -> tuple[str, bool]:
    return (text, False) if len(text) <= limit else (text[:limit], True)


def _outcome(outcome: RunOutcome) -> dict[str, Any]:
    failed = [c.detail for c in outcome.checks if str(c.verdict) != "pass"]
    return {
        "run_id": outcome.run_id,
        "outcome": str(outcome.outcome),
        "summary": outcome.reason,
        "steps": outcome.steps,
        "verified": outcome.verified,
        "failed_checks": failed,
        "cost_usd": round(outcome.metrics.cost_usd, 4),
        "error": outcome.error,
    }


class Tools:
    """Tool implementations bound to one configuration."""

    def __init__(
        self, cfg: Config, *, default_target: str = "browser", provider: Provider | None = None
    ) -> None:
        """``provider`` replaces the planner's model provider (tests)."""
        self._cfg = cfg
        self._provider = provider
        self._target = default_target
        self._runs: dict[str, _Run] = {}
        self._notes: set[asyncio.Task[None]] = set()

    def specs(self) -> list[dict[str, Any]]:
        """``tools/list`` entries."""
        return [dict(spec) for spec in TOOL_SPECS]

    async def call(
        self, name: str, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Run one tool; returns the structured result and extra content blocks."""
        handler = {
            "run_task": self.run_task,
            "observe": self.observe,
            "act": self.act,
            "assert_state": self.assert_state,
            "stop_run": self.stop_run,
            "get_trace": self.get_trace,
        }.get(name)
        if handler is None:
            raise ToolError(f"unknown tool: {name}")
        return await handler(args, progress)

    async def aclose(self) -> None:
        """Stop runs still going when the server exits."""
        for run in self._runs.values():
            run.task.cancel()
        for run in self._runs.values():
            with contextlib.suppress(BaseException):
                await run.task

    # --- run_task / stop_run / get_trace ----------------------------------------------------

    async def run_task(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Start a run; wait for it unless ``wait`` is false."""
        instruction = str(args.get("instruction") or "").strip()
        if not instruction:
            raise ToolError("instruction is required")
        target = str(args.get("target") or self._target)
        budget = args.get("budget") or {}
        try:
            assertions = [assertion_from_mapping(a) for a in args.get("assertions") or []]
        except (BadAssertion, TypeError) as exc:
            raise ToolError(str(exc)) from exc
        run_id = new_run_id()
        req = RunRequest(
            instruction=instruction,
            target=target,
            model=args.get("model"),
            policy=_policy_path(args.get("policy")),
            assertions=assertions,
            start_url=args.get("start_url"),
            budgets=Budgets(
                int(budget.get("max_steps", 60)),
                float(budget.get("max_minutes", 10.0)),
                float(budget.get("max_cost_usd", 1.0)),
            ),
            interactive=False,
            run_id=run_id,
        )
        state: dict[str, Any] = {"steps": 0, "run_row": {}}

        def listen(event: TraceEvent) -> None:
            if event.kind is TraceKind.RUN and not state["run_row"]:
                state["run_row"] = dict(event.row)
            if event.kind is TraceKind.COMMAND:
                state["steps"] += 1
                if progress is not None:
                    message = f"step {state['steps']}: {command_label(event.row)}"
                    task = asyncio.get_running_loop().create_task(progress(message))
                    self._notes.add(task)
                    task.add_done_callback(self._notes.discard)

        work = execute(self._cfg, req, listeners=[listen], provider=self._provider)
        task = asyncio.create_task(work)
        run = _Run(task=task, target=target, state=state)
        self._runs[run_id] = run
        if args.get("wait", True) is False:
            return {"run_id": run_id, "status": "running", "target": target}, []
        return await self._finish(run_id, run), []

    async def _finish(self, run_id: str, run: _Run) -> dict[str, Any]:
        try:
            outcome = await asyncio.shield(run.task)
        except asyncio.CancelledError:
            if run.task.cancelled() or run.stopped:
                return {"run_id": run_id, "outcome": "aborted", "summary": "stopped"}
            raise
        except (FileNotFoundError, PolicyUnavailable, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # a crash in the loop is reported, not raised as a protocol error
            raise ToolError(f"run {run_id} failed: {type(exc).__name__}: {exc}") from exc
        return _outcome(outcome)

    async def stop_run(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Stop a run started by this server and return its final outcome."""
        run_id = str(args.get("run_id") or "")
        run = self._runs.get(run_id)
        if run is None:
            raise ToolError(f"no run {run_id!r} was started by this server")
        if not run.task.done():
            run.stopped = True
            run.task.cancel()
            with contextlib.suppress(BaseException):
                await run.task
            await self._mark_aborted(run_id, run)
            return {"run_id": run_id, "outcome": "aborted", "summary": "stopped by stop_run"}, []
        return await self._finish(run_id, run), []

    async def _mark_aborted(self, run_id: str, run: _Run) -> None:
        sink = open_run_sink(self._cfg, run_id)
        now = datetime.now(UTC).isoformat()
        try:
            await sink.write(
                TraceEvent(
                    run_id=run_id,
                    kind=TraceKind.EVENT,
                    row={
                        "at_us": 0,
                        "kind": "stop",
                        "detail_json": json.dumps({"by": "mcp stop_run"}),
                    },
                )
            )
            if run.state.get("run_row"):
                row = run.state["run_row"] | {"finished_at": now, "outcome": "aborted"}
                await sink.write(TraceEvent(run_id=run_id, kind=TraceKind.RUN, row=row))
        finally:
            await sink.aclose()

    async def get_trace(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """A run's trace as JSON lines (redacted by default), capped, with a summary."""
        run_id = str(args.get("run_id") or "")
        redacted = args.get("redacted", True) is not False
        kinds = set(args.get("kinds") or [])
        max_rows = max(1, min(int(args.get("max_rows", 200)), 2000))
        home = self._cfg.home
        try:
            path = resolve_run(run_id or "last", home)
            run_id = path.parent.name
            rows = list(export_events(path, home, redact=redacted))
            summary = brief(show_run(path, home, redact=redacted))
        except TraceError as exc:  # TraceNotFound included
            raise ToolError(str(exc)) from exc
        running = run_id in self._runs and not self._runs[run_id].task.done()
        lines: list[str] = []
        size, truncated = 0, False
        selected = [e for e in rows if not kinds or str(e.kind) in kinds]
        for event in selected[-max_rows:]:
            line = json.dumps({"kind": str(event.kind), "row": event.row}, separators=(",", ":"))
            if size + len(line) > MAX_TRACE_CHARS:
                truncated = True
                break
            lines.append(line)
            size += len(line) + 1
        return {
            "run_id": run_id,
            "status": "running" if running else "finished",
            "summary": summary,
            "rows": len(lines),
            "total_rows": len(selected),
            "truncated": truncated or len(selected) > max_rows,
            "redacted": redacted,
            "jsonl": "\n".join(lines),
        }, []

    # --- observe / act / assert_state ---------------------------------------------------------

    @contextlib.asynccontextmanager
    async def _session(self, target: str) -> AsyncIterator[ExecutorClient]:
        busy = [r for r, run in self._runs.items() if run.target == target and not run.task.done()]
        if busy:
            raise ToolError(f"the {target} executor is busy with run {busy[0]}; stop_run it first")
        cfg = self._cfg
        capture = CaptureOptions(
            max_fps=cfg.capture.max_fps, max_width=cfg.capture.max_width, format=ImageFormat.PNG
        )
        client = ExecutorClient(executor_url_for(cfg, target), capture, token=cfg.executor_token)
        try:
            await client.connect()
        except ExecutorError as exc:
            hint = f"start one with: anydive executor start --target {target}"
            raise ToolError(f"{exc}; {hint}") from exc
        try:
            await client.send_instruction(1, InstructionSource.API)
            if await client.frames.wait_newer(None, 10.0) is None:
                raise ToolError("the executor sent no frame within 10 s")
            yield client
        finally:
            await client.close()

    async def observe(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The current frame reference and a readback summary."""
        target = str(args.get("target") or self._target)
        kind = str(args.get("kind") or "text")
        if kind not in ("text", "accessibility", "dom", "frame"):
            raise ToolError("kind must be text, accessibility, dom or frame")
        async with self._session(target) as client:
            frame = client.latest_frame()
            assert frame is not None
            out: dict[str, Any] = {
                "target": target,
                "frame": {
                    "frame_id": frame.frame_id,
                    "width": frame.width,
                    "height": frame.height,
                    "hash": frame.hash,
                },
            }
            if kind != "frame":
                query = args.get("query")
                inspect = InspectArgs.model_validate(
                    {"kind": kind, "max_nodes": int(args.get("max_nodes", 80))}
                    | ({"query": query} if isinstance(query, dict) else {})
                )
                try:
                    readback = await client.inspect(inspect)
                except ExecutorError as exc:
                    raise ToolError(str(exc)) from exc
                out["readback"] = _readback_summary(readback)
            extra: list[dict[str, Any]] = []
            if args.get("include_image") is True:
                extra.append(
                    {
                        "type": "image",
                        "data": frame.image.data,
                        "mimeType": f"image/{frame.image.format}",
                    }
                )
        return out, extra

    async def act(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Run C-2 commands in one batch, each reviewed by the policy gate first."""
        target = str(args.get("target") or self._target)
        raw = args.get("commands")
        if not isinstance(raw, list) or not raw:
            raise ToolError("commands must be a non-empty list of {type, args}")
        try:
            gate = load_gate(self._cfg.policy_path, interactive=False)
        except (FileNotFoundError, PolicyUnavailable) as exc:
            raise ToolError(str(exc)) from exc
        results: list[dict[str, Any]] = []
        denied: dict[str, Any] | None = None
        async with self._session(target) as client:
            frame = client.latest_frame()
            batch = client.new_id("b")
            pending: list[tuple[Command, asyncio.Future[Any]]] = []
            for item in raw:
                try:
                    ctype = CommandType(str(item.get("type")))
                    command = Command(
                        id=client.new_id("m"),
                        batch=batch,
                        revision=client.revision,
                        based_on_frame=frame.frame_id if frame and ctype in _POINTER else None,
                        state=CommandState.READY,
                        type=ctype,
                        args=dict(item.get("args") or {}),
                    )
                    command.decode_args()
                except (ValueError, AttributeError) as exc:
                    raise ToolError(f"bad command {item!r}: {exc}") from exc
                decision = await gate.review(
                    PlannedCommand(command), GateContext("mcp-act", "ci", frame, ())
                )
                if decision.verdict is not GateVerdict.ALLOW:
                    denied = {"type": str(ctype), "status": "denied", "reason": decision.reason}
                    break  # like a rejected command, the rest of the batch does not run
                pending.append((command, await client.submit(command)))
            for command, future in pending:
                try:
                    result = await asyncio.wait_for(future, 60)
                except (TimeoutError, ExecutorError) as exc:
                    results.append(
                        {"type": str(command.type), "status": "failed", "error": str(exc)}
                    )
                    continue
                entry = {"type": str(command.type), "status": str(result.status)}
                if result.error_code:
                    entry["error_code"] = str(result.error_code)
                results.append(entry)
        if denied is not None:
            results.append(denied)
        return {"target": target, "results": results}, []

    async def assert_state(
        self, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Check one assertion through readback; never acts."""
        target = str(args.get("target") or self._target)
        raw = args.get("assertion")
        if not isinstance(raw, dict):
            raise ToolError("assertion must be an object with a kind")
        try:
            assertion = assertion_from_mapping(raw)
        except BadAssertion as exc:
            raise ToolError(str(exc)) from exc
        async with self._session(target) as client:
            result = await ReadbackOracle().check(assertion, client)
        detail, _ = _cap(result.detail, 500)
        return {
            "kind": assertion.kind,
            "verdict": str(result.verdict),
            "detail": detail,
            "evidence_ref": result.evidence_ref,
        }, []


def _policy_path(value: Any) -> Path | None:
    """A policy path from tool input, with ``~`` expanded."""
    if not value:
        return None
    text = str(value)
    if text.startswith("~/"):
        text = str(Path.home()) + text[1:]
    return Path(text)


def _readback_summary(readback: ReadbackBody) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": str(readback.kind), "truncated": readback.truncated}
    if readback.url:
        out["url"] = readback.url
    if readback.kind is InspectKind.TEXT:
        text = str(readback.payload.get("text", ""))
        out["text"], cut = _cap(text)
        out["truncated"] = readback.truncated or cut
        return out
    nodes = readback.payload.get("nodes") or []
    compact: list[str] = []
    _flatten(nodes, compact, depth=0)
    out["nodes"] = len(compact)
    body, cut = _cap("\n".join(compact))
    out["tree"] = body
    out["truncated"] = readback.truncated or cut
    return out


def _flatten(nodes: Any, out: list[str], depth: int) -> None:
    if not isinstance(nodes, list):
        return
    for node in nodes:
        if not isinstance(node, dict):
            continue
        parts = [str(node.get("role") or "node")]
        for key in ("name", "value"):
            if node.get(key):
                parts.append(f"{key}={str(node[key])[:80]!r}")
        if node.get("states"):
            parts.append("[" + ",".join(map(str, node["states"])) + "]")
        if node.get("ref"):
            parts.append(f"ref={node['ref']}")
        box = node.get("bounds")
        if isinstance(box, dict) and {"x", "y", "width", "height"} <= box.keys():
            parts.append(f"@({box['x']},{box['y']},{box['width']}x{box['height']})")
        out.append("  " * depth + " ".join(parts))
        _flatten(node.get("children"), out, depth + 1)
