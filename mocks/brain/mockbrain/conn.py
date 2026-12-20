"""One brain-side C-1 connection that records traffic and checks executor invariants.

Invariants checked on every message from the executor (each breach is recorded as a violation
with the C-1/C-3 rule it breaks):

- the first message is ``hello``; every message validates against the envelope schema;
- the session id is constant, ``seq`` starts at 1 and grows by one, ``ts_us`` never decreases;
- frames: unique ids, a hash different from the previous frame, no closer than 1/max_fps,
  no wider than max_width;
- results: one per registered command, in first-seen order (C-1 rules 2 and 3), duplicates only
  for ids sent twice; an inspect's readback arrives before its result; timings are ordered.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TextIO

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from mockbrain.schema import envelope_errors

Message = dict[str, Any]


class ScenarioFailure(Exception):
    """An expectation or invariant failed. The message says which rule and why."""


@dataclass
class _Cmd:
    first_state: str
    upgraded: bool = False
    sends: int = 1
    dups_allowed: int = 0
    results: int = 0
    dup_results: int = 0
    is_inspect: bool = False
    readback: bool = False


@dataclass
class Connection:
    """A live connection. Use ``open()``; messages are buffered until consumed."""

    url: str
    name: str
    record: TextIO | None = None
    max_fps: float = 0.0
    max_width: int = 0
    ws: ClientConnection | None = None
    session: str | None = None
    seq: int = 0
    started: float = field(default_factory=time.monotonic)
    inbox: list[Message] = field(default_factory=list)
    consumed: set[int] = field(default_factory=set)
    violations: list[str] = field(default_factory=list)
    closed: bool = False
    ready_sent: bool = False
    frames: list[Message] = field(default_factory=list)
    _last_seq: int = 0
    _last_ts: int = -1
    _cmds: dict[str, _Cmd] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)
    _cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    _reader: asyncio.Task[None] | None = None

    async def open(self, token: str | None = None) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else None
        self.ws = await connect(self.url, max_size=None, additional_headers=headers)
        self._reader = asyncio.create_task(self._read())

    async def close(self) -> None:
        if self.ws is not None:
            await self.ws.close()
        if self._reader is not None:
            await asyncio.gather(self._reader, return_exceptions=True)

    def _log(self, direction: str, payload: Any) -> None:
        if self.record is not None:
            at = round((time.monotonic() - self.started) * 1000, 3)
            line = {"conn": self.name, "dir": direction, "at_ms": at, "msg": payload}
            self.record.write(json.dumps(line) + "\n")

    def violate(self, rule: str, text: str) -> None:
        self.violations.append(f"[{self.name}] {rule}: {text}")

    # --- sending ---------------------------------------------------------------------------

    async def send_raw(self, text: str) -> None:
        assert self.ws is not None
        self._log("out", text)
        await self.ws.send(text)

    async def send(self, mtype: str, body: Message, register: bool = True) -> int:
        """Send one envelope; returns its seq. Commands are tracked for result checks."""
        self.seq += 1
        ts = int((time.monotonic() - self.started) * 1e6)
        env = {
            "v": 0,
            "type": mtype,
            "session": self.session or "",
            "seq": self.seq,
            "ts_us": ts,
            "body": body,
        }
        if mtype == "ready":
            self.ready_sent = True
            cap = body.get("capture", {})
            self.max_fps, self.max_width = (
                float(cap.get("max_fps", 0)),
                int(cap.get("max_width", 0)),
            )
        if mtype == "command" and register and self.ready_sent:
            self._track(body)
        assert self.ws is not None
        self._log("out", env)
        await self.ws.send(json.dumps(env))
        return self.seq

    def _track(self, body: Message) -> None:
        cid, state = str(body["id"]), str(body.get("state", "ready"))
        c = self._cmds.get(cid)
        if c is None:
            self._cmds[cid] = _Cmd(state, is_inspect=body.get("type") == "inspect")
            self._order.append(cid)
            return
        c.sends += 1
        if (
            c.first_state == "announced"
            and not c.upgraded
            and state != "announced"
            and not c.results
        ):
            c.upgraded = True
        else:
            c.dups_allowed += 1

    # --- receiving -------------------------------------------------------------------------

    async def _read(self) -> None:
        assert self.ws is not None
        try:
            async for raw in self.ws:
                self._receive(raw)
                async with self._cond:
                    self._cond.notify_all()
        except ConnectionClosed:
            pass
        finally:
            self.closed = True
            async with self._cond:
                self._cond.notify_all()

    def _receive(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            self.violate("C-1 envelope", f"not JSON: {raw[:80]!r}")
            return
        self._log("in", msg)
        idx = len(self.inbox)
        self.inbox.append(msg)
        for err in envelope_errors(msg):
            self.violate("C-1 schema", f"{msg.get('type')} #{msg.get('seq')}: {err}")
        if not isinstance(msg, dict):
            return
        self._check_envelope(idx, msg)
        body = msg.get("body") or {}
        if msg.get("type") == "frame":
            self._check_frame(body)
        elif msg.get("type") == "readback":
            c = self._cmds.get(str(body.get("id")))
            if c is not None:
                if c.results:
                    self.violate("C-1 readback", f"readback for {body.get('id')} after its result")
                c.readback = True
        elif msg.get("type") == "result":
            self._check_result(msg, body)

    def _check_envelope(self, idx: int, msg: Message) -> None:
        if idx == 0 and msg.get("type") not in ("hello", "error"):
            self.violate("C-1 hello", f"first message is {msg.get('type')}, not hello")
        if msg.get("type") == "hello":
            if self.session is not None:
                self.violate("C-1 hello", "second hello on one connection")
            self.session = msg.get("session")
        elif self.session is not None and msg.get("session") != self.session:
            self.violate("C-1 envelope", f"session {msg.get('session')} != {self.session}")
        seq, ts = msg.get("seq"), msg.get("ts_us")
        if isinstance(seq, int) and seq != self._last_seq + 1:
            self.violate("C-1 envelope", f"seq {seq} after {self._last_seq}: must grow by one")
        if isinstance(seq, int):
            self._last_seq = seq
        if isinstance(ts, int):
            if ts < self._last_ts:
                self.violate("C-1 envelope", f"ts_us went back: {ts} < {self._last_ts}")
            self._last_ts = ts

    def _check_frame(self, body: Message) -> None:
        prev = self.frames[-1] if self.frames else None
        if any(f.get("frame_id") == body.get("frame_id") for f in self.frames):
            self.violate("C-1 frame", f"frame id {body.get('frame_id')} reused")
        if prev is not None:
            if prev.get("hash") == body.get("hash"):
                self.violate("C-1 frame", f"frame {body.get('frame_id')} sent without a change")
            gap = int(body.get("captured_at_us", 0)) - int(prev.get("captured_at_us", 0))
            if self.max_fps and gap < 0.9e6 / self.max_fps:
                self.violate(
                    "C-1 frame", f"frames {gap} us apart, faster than max_fps {self.max_fps}"
                )
        if self.max_width and int(body.get("width", 0)) > self.max_width:
            self.violate("C-1 frame", f"width {body.get('width')} > max_width {self.max_width}")
        self.frames.append(body)

    def _check_result(self, msg: Message, body: Message) -> None:
        cid = str(body.get("id"))
        c = self._cmds.get(cid)
        if c is None:
            self.violate("C-1 result", f"result for {cid}, which was never accepted")
            return
        if body.get("error_code") == "duplicate_id" and c.dup_results < c.dups_allowed:
            c.dup_results += 1
            return
        c.results += 1
        if c.results > 1:
            self.violate("C-1 result", f"more than one result for {cid}")
            return
        pos = self._order.index(cid)
        missing = [x for x in self._order[:pos] if not self._cmds[x].results]
        if missing:
            self.violate("C-1 rule 2", f"result for {cid} before earlier {', '.join(missing)}")
        if c.is_inspect and body.get("status") == "succeeded" and not c.readback:
            self.violate("C-1 readback", f"inspect {cid} succeeded without a readback before it")
        s, f = body.get("started_us"), body.get("finished_us")
        if isinstance(s, int) and isinstance(f, int) and not s <= f <= int(msg.get("ts_us", f)):
            self.violate("C-1 result", f"{cid} timing out of order: started {s}, finished {f}")

    def pending_results(self) -> list[str]:
        """Registered commands still without a result."""
        return [x for x in self._order if not self._cmds[x].results]

    # --- waiting ---------------------------------------------------------------------------

    async def next(self, pred: Callable[[Message], bool], within: float, what: str) -> Message:
        """The next unconsumed message matching pred; raise after `within` seconds or on close."""
        deadline = time.monotonic() + within
        async with self._cond:
            while True:
                for i, m in enumerate(self.inbox):
                    if i not in self.consumed and pred(m):
                        self.consumed.add(i)
                        return m
                left = deadline - time.monotonic()
                if self.closed:
                    raise ScenarioFailure(f"connection closed while waiting for {what}")
                if left <= 0:
                    raise ScenarioFailure(f"no {what} within {within:.1f}s")
                try:
                    await asyncio.wait_for(self._cond.wait(), left)
                except TimeoutError:
                    pass

    def skip(self, mtype: str) -> None:
        """Mark every buffered message of mtype as consumed."""
        for i, m in enumerate(self.inbox):
            if m.get("type") == mtype:
                self.consumed.add(i)

    def unconsumed(self, mtype: str) -> list[Message]:
        return [
            m for i, m in enumerate(self.inbox) if i not in self.consumed and m.get("type") == mtype
        ]

    async def wait_closed(self, within: float) -> bool:
        deadline = time.monotonic() + within
        async with self._cond:
            while not self.closed:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                try:
                    await asyncio.wait_for(self._cond.wait(), left)
                except TimeoutError:
                    return self.closed
        return True

    def latest_frame_id(self) -> str | None:
        return str(self.frames[-1]["frame_id"]) if self.frames else None
