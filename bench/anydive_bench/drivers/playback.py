"""Brain-side playback of a fixed plan against a C-1 executor, writing a C-7 trace.

Used by the mock driver (plans from task files) and the replay driver (plans from recorded
traces). It speaks C-1 like a brain: hello, ready, instruction, commands marked ready and based
on the latest frame, an ``inspect`` at the end, stop. Model calls are simulated by sleeping for
the planned think time and are written to the trace with the planned token counts.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from anydive_bench.drivers.base import TraceWriter

INPUT_TYPES = frozenset({"move", "click", "drag", "scroll", "press", "hold", "release", "text"})
# Simulated UI reaction to each input: a status strip at the bottom of the fake screen, below
# every 24 x 24 freshness box the tasks use, so reactions never make the next command stale.
STATUS_REGION = {"x": 0, "y": 790, "width": 1280, "height": 10}
RESULT_TIMEOUT_S = 20.0


class PlaybackError(RuntimeError):
    """The executor broke the protocol or went away."""


@dataclass(frozen=True, slots=True)
class PlannedBatch:
    """One simulated model turn and the commands it returns."""

    commands: tuple[Mapping[str, Any], ...]
    think_ms: float = 900.0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    when: str = "always"
    provider: str = "mock"
    model: str = "steady"


@dataclass(frozen=True, slots=True)
class Fault:
    """A scripted executor fault on one planned command (FakeScreen trigger)."""

    batch: int
    command: int
    op: str = "fail"
    code: str = "target_error"
    ms: int = 0


@dataclass(frozen=True, slots=True)
class Playback:
    """A whole plan plus how the fake screen behaves."""

    batches: tuple[PlannedBatch, ...]
    faults: tuple[Fault, ...] = ()
    screen_text: str = ""
    command_ms: int = 35
    text_chunk_ms: int = 10


@dataclass(frozen=True, slots=True)
class PlayResult:
    """``plan_ok``: every halted batch was followed by a successful recovery batch."""

    plan_ok: bool
    screen_text: str
    batches_run: int


def command_id(batch: int, index: int) -> str:
    """Deterministic command id for a planned command."""
    return f"c-{batch:02d}-{index:02d}"


def fake_screen(pb: Playback) -> dict[str, Any]:
    """FakeScreen script (ADR-0005) for a playback: timing, readback text and triggers."""
    failing = {(f.batch, f.command) for f in pb.faults if f.op == "fail"}
    triggers: list[dict[str, Any]] = []
    for bi, batch in enumerate(pb.batches):
        for ci, cmd in enumerate(batch.commands):
            changes = cmd.get("changes", cmd["type"] in INPUT_TYPES)
            if changes and (bi, ci) not in failing:
                triggers.append(
                    {
                        "on": {"command": command_id(bi, ci), "phase": "finish"},
                        "do": [{"op": "change", "region": STATUS_REGION}],
                    }
                )
    for f in pb.faults:
        action: dict[str, Any] = {"op": f.op}
        if f.op == "fail":
            action |= {"code": f.code, "detail": "scripted fault"}
        elif f.op == "delay":
            action["ms"] = f.ms
        elif f.op == "change":
            action["region"] = STATUS_REGION
        triggers.append(
            {"on": {"command": command_id(f.batch, f.command), "phase": "start"}, "do": [action]}
        )
    return {
        "command_ms": pb.command_ms,
        "text_chunk_ms": pb.text_chunk_ms,
        "readbacks": {"text": {"text": pb.screen_text}},
        "triggers": triggers,
    }


@dataclass
class _Conn:
    ws: ClientConnection
    trace: TraceWriter
    session: str = ""
    seq: int = 0
    latest_frame: str | None = None
    first_frame: asyncio.Event = field(default_factory=asyncio.Event)
    stop_ack: asyncio.Event = field(default_factory=asyncio.Event)
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    readbacks: dict[str, dict[str, Any]] = field(default_factory=dict)
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    hello: dict[str, Any] | None = None
    error: str | None = None

    async def send(self, mtype: str, body: Mapping[str, Any]) -> None:
        self.seq += 1
        env = {
            "v": 0,
            "type": mtype,
            "session": self.session,
            "seq": self.seq,
            "ts_us": self.trace.now_us(),
            "body": body,
        }
        await self.ws.send(json.dumps(env))

    async def reader(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                await self._dispatch(msg)
        except ConnectionClosed:
            pass
        finally:
            async with self.changed:
                self.error = self.error or "connection closed"
                self.changed.notify_all()

    async def _dispatch(self, msg: Mapping[str, Any]) -> None:
        mtype, body = msg.get("type"), msg.get("body", {})
        if mtype == "hello":
            self.session = str(msg.get("session", ""))
            self.hello = dict(body)
        elif mtype == "frame":
            self.latest_frame = body["frame_id"]
            await self.trace.row(
                "frame",
                {
                    k: body.get(k)
                    for k in ("frame_id", "captured_at_us", "display", "width", "height", "hash")
                },
            )
            self.first_frame.set()
        elif mtype == "readback":
            self.readbacks[body["id"]] = dict(body)
        elif mtype == "result":
            await self.trace.row(
                "result",
                {
                    k: body.get(k)
                    for k in (
                        "id",
                        "status",
                        "error_code",
                        "started_us",
                        "finished_us",
                        "queue_wait_us",
                    )
                },
            )
            self.results[body["id"]] = dict(body)
        elif mtype == "stop":
            self.stop_ack.set()
        elif mtype == "error":
            self.error = f"executor error {body.get('code')}: {body.get('detail', '')}"
        async with self.changed:
            self.changed.notify_all()

    async def wait_results(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        async def _all() -> None:
            async with self.changed:
                await self.changed.wait_for(
                    lambda: all(i in self.results for i in ids) or self.error is not None
                )

        await asyncio.wait_for(_all(), RESULT_TIMEOUT_S)
        missing = [i for i in ids if i not in self.results]
        if missing:
            raise PlaybackError(f"no result for {missing}: {self.error}")
        return [self.results[i] for i in ids]


async def _model_call(conn: _Conn, bi: int, batch: PlannedBatch) -> tuple[str, int]:
    """Simulate one planner call; returns (call id, first_action_us)."""
    call_id = f"m-{bi:02d}"
    started = conn.trace.now_us()
    await asyncio.sleep(batch.think_ms / 1000)
    first_action = conn.trace.now_us()
    await conn.trace.row(
        "model_call",
        {
            "call_id": call_id,
            "role": "planner",
            "provider": batch.provider,
            "model": batch.model,
            "started_us": started,
            "first_token_us": started + int(batch.think_ms * 600),
            "first_action_us": first_action,
            "finished_us": first_action + 30_000,
            "input_tokens": batch.tokens_in,
            "cached_tokens": batch.tokens_cached,
            "output_tokens": batch.tokens_out,
        },
    )
    return call_id, first_action


async def _run_batch(conn: _Conn, bi: int, batch: PlannedBatch) -> bool:
    """Send a batch and wait for its results; returns True when it halted."""
    call_id, _ = await _model_call(conn, bi, batch)
    ids: list[str] = []
    for ci, cmd in enumerate(batch.commands):
        cid = command_id(bi, ci)
        ids.append(cid)
        args = dict(cmd.get("args", {}))
        body: dict[str, Any] = {
            "id": cid,
            "batch": f"b-{bi:02d}",
            "revision": 1,
            "state": "ready",
            "type": cmd["type"],
            "args": args,
            "deadline_ms": 15000,
        }
        if conn.latest_frame:
            body["based_on_frame"] = conn.latest_frame
        await conn.trace.row(
            "command",
            {
                "id": cid,
                "batch": body["batch"],
                "call_id": call_id,
                "revision": 1,
                "based_on_frame": body.get("based_on_frame"),
                "type": cmd["type"],
                "args_json": json.dumps(args, separators=(",", ":")),
                "ready_us": conn.trace.now_us(),
            },
        )
        await conn.send("command", body)
    results = await conn.wait_results(ids)
    return any(r["status"] != "succeeded" for r in results)


async def _inspect_text(conn: _Conn) -> str:
    cid = "c-inspect"
    args = {"kind": "text"}
    await conn.trace.row(
        "command",
        {
            "id": cid,
            "batch": "b-inspect",
            "revision": 1,
            "type": "inspect",
            "args_json": json.dumps(args),
            "ready_us": conn.trace.now_us(),
        },
    )
    await conn.send(
        "command",
        {
            "id": cid,
            "batch": "b-inspect",
            "revision": 1,
            "state": "ready",
            "type": "inspect",
            "args": args,
        },
    )
    await conn.wait_results([cid])
    payload = conn.readbacks.get(cid, {}).get("payload", {})
    return str(payload.get("text", ""))


async def play(pb: Playback, url: str, trace: TraceWriter, instruction: str) -> PlayResult:
    """Run the plan against the executor at ``url``."""
    async with connect(url, max_size=None) as ws:
        conn = _Conn(ws=ws, trace=trace)
        reader = asyncio.create_task(conn.reader())
        try:
            async with conn.changed:
                await asyncio.wait_for(
                    conn.changed.wait_for(lambda: conn.hello is not None or conn.error is not None),
                    5,
                )
            if conn.hello is None:
                raise PlaybackError(f"no hello: {conn.error}")
            await conn.send(
                "ready",
                {
                    "version": conn.hello["protocol_versions"][0],
                    "capture": {"max_fps": 4, "max_width": 1280, "format": "png"},
                    "hard_rules": {},
                    "interactive": False,
                },
            )
            await conn.send("instruction", {"revision": 1, "source": "text"})
            await trace.row(
                "instruction",
                {
                    "run_id": trace.run_id,
                    "revision": 1,
                    "source": "text",
                    "text": instruction,
                    "at_us": trace.now_us(),
                },
            )
            await asyncio.wait_for(conn.first_frame.wait(), 5)
            halted = pending = False
            ran = 0
            for bi, batch in enumerate(pb.batches):
                if (batch.when == "after_halt" and not halted) or (
                    batch.when == "after_ok" and halted
                ):
                    continue
                recovering = batch.when == "after_halt"
                halted = await _run_batch(conn, bi, batch)
                ran += 1
                if halted:
                    pending = True
                elif recovering:
                    pending = False
            screen = await _inspect_text(conn)
            await conn.send("stop", {"reason": "done"})
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(conn.stop_ack.wait(), 2)
            return PlayResult(
                plan_ok=not pending and not halted, screen_text=screen, batches_run=ran
            )
        finally:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
