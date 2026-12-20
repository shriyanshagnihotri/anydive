"""Async WebSocket client for the C-1 wire protocol (A-5.1).

One :class:`ExecutorClient` is one C-1 session: it connects, reads ``hello``, sends ``ready``,
then keeps a reader task that files every incoming message:

- ``frame`` into a :class:`~anydive.loop.frames.FrameCache`;
- ``result`` and ``readback`` onto the future of the command they answer;
- ``approval.reply`` onto the pending approval request;
- ``takeover``, ``error``, ``stop`` and the end of the connection into :attr:`events`.

A disconnect ends the session (ADR-0002: nothing resumes). Pending futures fail with
:class:`ExecutorDisconnected`; the loop starts a new session with :func:`connect_with_retry`.
The client implements C-6 ``ExecutorSession``, so oracles and actors can read through it.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from pydantic import ValidationError
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from anydive.config import Secret
from anydive.loop.frames import FrameCache
from anydive.proto import (
    ENVELOPE_BODY_TYPES,
    SCHEMA_VERSION,
    ApprovalBy,
    ApprovalDecision,
    ApprovalReplyBody,
    ApprovalRequestBody,
    CaptureOptions,
    Command,
    CommandState,
    CommandType,
    Envelope,
    ErrorBody,
    FrameBody,
    HardRules,
    HelloBody,
    InspectArgs,
    InstructionBody,
    InstructionSource,
    MessageType,
    OverlayBody,
    ProtoModel,
    ReadbackBody,
    ReadyBody,
    ResultBody,
    ResultStatus,
    ResumeBody,
    StopBody,
    StopReason,
    TakeoverBody,
)

__all__ = [
    "HANDOFF_CLASS",
    "DisconnectEvent",
    "ExecutorClient",
    "ExecutorDisconnected",
    "ExecutorError",
    "ProtocolErrorEvent",
    "ReconnectPolicy",
    "SessionEvent",
    "StopEvent",
    "TakeoverEvent",
    "choose_version",
    "connect_with_retry",
]

log = logging.getLogger(__name__)

#: The C-1 version this brain speaks, as "major.minor".
PROTOCOL_VERSION: Final = ".".join(SCHEMA_VERSION.split(".")[:2])
_MAX_MESSAGE_BYTES: Final = 64 * 1024 * 1024


#: approval.request class of a hand-off card (RFC 0005), and its default and longest wait.
HANDOFF_CLASS: Final = "handoff"
HANDOFF_TIMEOUT_S: Final = 600
HANDOFF_SUMMARY_MAX: Final = 500
#: Seconds past the card's own timeout before the brain stops waiting for a hand-off reply.
HANDOFF_GRACE_S: Final = 2


class ExecutorError(Exception):
    """The executor session cannot be used. Messages never contain secrets."""


class ExecutorDisconnected(ExecutorError):
    """The connection closed; the session is over (ADR-0002)."""


# --- events -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TakeoverEvent:
    """A human took control (C-1 ``takeover``). Execution is already paused."""

    body: TakeoverBody


@dataclass(frozen=True, slots=True)
class ProtocolErrorEvent:
    """The executor reported a protocol-level problem (C-1 ``error``)."""

    body: ErrorBody


@dataclass(frozen=True, slots=True)
class StopEvent:
    """The executor sent ``stop``; the session ends."""

    body: StopBody


@dataclass(frozen=True, slots=True)
class DisconnectEvent:
    """The connection closed without a ``stop``."""

    detail: str


SessionEvent = TakeoverEvent | ProtocolErrorEvent | StopEvent | DisconnectEvent


def choose_version(offered: list[str], wanted: str = PROTOCOL_VERSION) -> str:
    """Pick the version for ``ready``: ``wanted`` if offered, else the highest offered minor of
    the same major. Raises :class:`ExecutorError` when the majors differ."""
    if wanted in offered:
        return wanted
    major = wanted.split(".")[0]
    same = [v for v in offered if v.split(".")[0] == major]
    if not same:
        raise ExecutorError(f"executor speaks {offered}, this brain speaks {wanted}")
    return max(same, key=lambda v: tuple(int(p) for p in v.split(".") if p.isdigit()))


# --- client -----------------------------------------------------------------------------------


class ExecutorClient:
    """One C-1 session with an executor. Use :meth:`connect`, then :meth:`close`."""

    def __init__(
        self,
        url: str,
        capture: CaptureOptions,
        *,
        token: Secret | None = None,
        hard_rules: HardRules | None = None,
        interactive: bool = True,
        frame_capacity: int = 64,
        open_timeout: float = 5.0,
    ) -> None:
        self.url = url
        self._capture = capture
        self._token = token
        self._hard_rules = hard_rules or HardRules()
        self._interactive = interactive
        self._open_timeout = open_timeout
        self.frames = FrameCache(frame_capacity)
        self.events: asyncio.Queue[SessionEvent] = asyncio.Queue()
        self.hello: HelloBody | None = None
        self.version: str | None = None
        self.session_id = ""
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._seq = itertools.count(1)
        self._t0 = time.monotonic_ns()
        self._results: dict[str, asyncio.Future[ResultBody]] = {}
        #: Ids of launch commands awaiting their result.
        self._launches: set[str] = set()
        self._readbacks: dict[str, asyncio.Future[ReadbackBody]] = {}
        self._approvals: dict[str, asyncio.Future[ApprovalReplyBody]] = {}
        #: Announced commands not yet readied or withdrawn, and results that arrived for them
        #: meanwhile (skipped after a batch halt): one result per command (A-6.9).
        self._announced: set[str] = set()
        self._early: dict[str, ResultBody] = {}
        self._handoffs = 0
        self._closed = asyncio.Event()
        self._ids = itertools.count(1)
        #: The highest revision this client has declared (instruction, resume or command).
        self.revision = 0

    # --- lifecycle ----------------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        """True once the session ended."""
        return self._closed.is_set()

    async def wait_closed(self) -> None:
        """Wait until the session ended."""
        await self._closed.wait()

    async def connect(self) -> HelloBody:
        """Open the WebSocket, read ``hello``, send ``ready`` and start reading.

        Raises :class:`ExecutorError` when the executor is unreachable or speaks another
        major version.
        """
        headers = {"Authorization": f"Bearer {self._token.reveal()}"} if self._token else None
        try:
            self._ws = await connect(
                self.url,
                additional_headers=headers,
                max_size=_MAX_MESSAGE_BYTES,
                open_timeout=self._open_timeout,
            )
            raw = await asyncio.wait_for(self._ws.recv(), self._open_timeout)
        except (OSError, InvalidHandshake, TimeoutError, ConnectionClosed) as exc:
            await self._abort()
            raise ExecutorError(f"cannot reach executor at {self.url}: {exc}") from exc
        env, body = _decode(raw)
        if env is None or not isinstance(body, HelloBody):
            await self._abort()
            raise ExecutorError(f"expected hello, got {env.type if env else 'invalid message'}")
        self.hello, self.session_id = body, env.session
        try:
            self.version = choose_version(body.protocol_versions)
        except ExecutorError:
            await self._abort()
            raise
        ready = ReadyBody(
            version=self.version,
            capture=self._capture,
            hard_rules=self._hard_rules,
            interactive=self._interactive,
        )
        await self._send(MessageType.READY, ready)
        self._reader = asyncio.create_task(self._read(), name="executor-reader")
        return body

    async def close(self, reason: StopReason = StopReason.DONE, ack_wait_s: float = 2.0) -> None:
        """Send ``stop``, wait briefly for the ack, then close the connection."""
        if self._ws is not None and not self.closed:
            with contextlib.suppress(ConnectionClosed, ExecutorDisconnected):
                await self._send(MessageType.STOP, StopBody(reason=reason))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closed.wait(), ack_wait_s)
        await self._abort()

    async def _abort(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader
        self._finish("connection closed by the brain")

    def _finish(self, detail: str) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        exc = ExecutorDisconnected(detail)
        for futures in (self._results, self._readbacks, self._approvals):
            for fut in futures.values():
                if not fut.done():
                    fut.set_exception(exc)
                    fut.exception()  # mark retrieved; callers may have moved on
            futures.clear()

    # --- sending ------------------------------------------------------------------------------

    def now_us(self) -> int:
        """Microseconds on this client's monotonic clock since it was created."""
        return (time.monotonic_ns() - self._t0) // 1000

    def new_id(self, prefix: str = "c") -> str:
        """A command or batch id unique within this session."""
        return f"{prefix}{next(self._ids):06d}"

    async def _send(self, mtype: MessageType, body: ProtoModel) -> None:
        if self._ws is None or self.closed:
            raise ExecutorDisconnected("session is not open")
        env = Envelope(
            v=0,
            type=mtype,
            session=self.session_id,
            seq=next(self._seq),
            ts_us=self.now_us(),
            body=body.to_dict(),
        )
        try:
            await self._ws.send(env.to_json())
        except ConnectionClosed as exc:
            self._finish(f"send failed: {exc}")
            raise ExecutorDisconnected("connection closed while sending") from exc

    async def send_instruction(self, revision: int, source: InstructionSource) -> None:
        """Declare the current revision (C-1 ``instruction``). The text stays in the brain."""
        await self._send(MessageType.INSTRUCTION, InstructionBody(revision=revision, source=source))
        self.revision = max(self.revision, revision)

    async def send_resume(self, revision: int) -> None:
        """Lift a takeover pause with a new, higher revision (C-1 ``resume``)."""
        await self._send(MessageType.RESUME, ResumeBody(revision=revision))
        self.revision = max(self.revision, revision)

    async def announce(self, command: Command) -> None:
        """Send a command with ``state: announced`` to reserve its place in the queue."""
        self._future(self._results, command.id)
        self._announced.add(command.id)
        await self._send(
            MessageType.COMMAND, command.model_copy(update={"state": CommandState.ANNOUNCED})
        )

    async def submit(self, command: Command) -> asyncio.Future[ResultBody]:
        """Send a command as ready and return the future of its result.

        An announced command the executor already answered (skipped after its batch halted) is
        not sent again: its future holds that result.
        """
        if (early := self._answered(command.id)) is not None:
            return early
        fut = self._future(self._results, command.id)
        self.revision = max(self.revision, command.revision)
        if command.type is CommandType.INSPECT:
            self._future(self._readbacks, command.id)
        elif command.type is CommandType.LAUNCH:
            self._launches.add(command.id)
        await self._send(
            MessageType.COMMAND, command.model_copy(update={"state": CommandState.READY})
        )
        return fut

    async def withdraw(self, command: Command) -> asyncio.Future[ResultBody]:
        """Drop an announced command (RFC 0001). It is rejected with ``withdrawn``, unless the
        executor already answered it (see :meth:`submit`)."""
        if (early := self._answered(command.id)) is not None:
            return early
        fut = self._future(self._results, command.id)
        await self._send(
            MessageType.COMMAND,
            command.model_copy(update={"state": CommandState.WITHDRAWN, "args": None}),
        )
        return fut

    def readback(self, command_id: str) -> asyncio.Future[ReadbackBody] | None:
        """The future of an inspect command's readback, if one was submitted."""
        return self._readbacks.get(command_id)

    async def show_label(self, label: str | None, *, clear: bool = False) -> None:
        """Set the overlay's step label (C-1 ``overlay``); ``clear`` removes it and any strokes.
        A no-op when the target has no overlay. Never raises for a closed session."""
        if self.closed or self.hello is None or not self.hello.capabilities.overlay:
            return
        body = OverlayBody(label=label, clear=clear or None)
        with contextlib.suppress(ExecutorDisconnected, ConnectionClosed):
            await self._send(MessageType.OVERLAY, body)

    async def request_approval(
        self, command_id: str, summary: str, timeout_s: int, action_class: str | None = None
    ) -> ApprovalReplyBody:
        """Ask a human through the overlay (C-1 ``approval.request``). A timeout is a deny."""
        fut = self._future(self._approvals, command_id)
        body = ApprovalRequestBody.model_validate(
            {"command_id": command_id, "summary": summary, "timeout_s": timeout_s}
            | ({"class": action_class} if action_class else {})
        )
        await self._send(MessageType.APPROVAL_REQUEST, body)
        return await fut

    def _answered(self, command_id: str) -> asyncio.Future[ResultBody] | None:
        self._announced.discard(command_id)
        body = self._early.pop(command_id, None)
        if body is None:
            return None
        fut: asyncio.Future[ResultBody] = asyncio.get_running_loop().create_future()
        fut.set_result(body)
        return fut

    async def request_handoff(self, task: str, timeout_s: int = HANDOFF_TIMEOUT_S) -> bool:
        """Hand the screen to the person for something only they may do (sign in, a password,
        2FA, a captcha) and wait until they say they are done (RFC 0005). The overlay shows a
        "Your turn" card; while it is up the person's input is not a takeover.

        True only when the person pressed continue (⌥⏎) on the overlay: an allow ``by`` anything
        but ``overlay`` does not count. Stop, a timeout (the executor's or, a little later, the
        brain's own) and no overlay are all False. This is the overlay transport only; the loop
        hands off through ``anydive.safety.approval.hand_off`` so a terminal can answer too. The
        agent never types credentials: it asks for a hand-off instead."""
        self._handoffs += 1
        command_id = f"handoff-{self._handoffs}"
        what = " ".join(task.split()).rstrip(".") or "Your turn"
        summary = f"{what}, then press ⌥⏎ to continue."
        if len(summary) > HANDOFF_SUMMARY_MAX:
            summary = what[: HANDOFF_SUMMARY_MAX - 1] + "…"
        wait_s = min(max(timeout_s, 1), HANDOFF_TIMEOUT_S)
        try:
            reply = await asyncio.wait_for(
                self.request_approval(command_id, summary, wait_s, HANDOFF_CLASS),
                wait_s + HANDOFF_GRACE_S,
            )
        except TimeoutError:
            self._approvals.pop(command_id, None)
            log.warning("hand-off %s got no reply in %d s; stopping", command_id, wait_s)
            return False
        return reply.decision is ApprovalDecision.ALLOW and reply.by is ApprovalBy.OVERLAY

    def _future[T](self, table: dict[str, asyncio.Future[T]], key: str) -> asyncio.Future[T]:
        if self.closed:
            raise ExecutorDisconnected("session is not open")
        fut = table.get(key)
        if fut is None or fut.done():
            fut = asyncio.get_running_loop().create_future()
            table[key] = fut
        return fut

    # --- C-6 ExecutorSession ------------------------------------------------------------------

    def latest_frame(self) -> FrameBody | None:
        """The newest frame received, or None before the first one."""
        return self.frames.latest()

    async def run(self, command: Command) -> ResultBody:
        """Send a ready command and wait for its result."""
        return await (await self.submit(command))

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        """Run an inspect command in its own batch and return its readback.

        Raises :class:`ExecutorError` when the executor did not run it.
        """
        cid = self.new_id("i")
        command = Command(
            id=cid,
            batch=cid,
            revision=self.revision,
            based_on_frame=based_on_frame,
            state=CommandState.READY,
            type=CommandType.INSPECT,
            args=args.to_dict(),
        )
        result = await self.run(command)
        readback = self._readbacks.pop(cid, None)
        if readback is not None and readback.done():
            return readback.result()
        raise ExecutorError(f"inspect {cid} {result.status}: {result.error_code or ''}")

    # --- reading ------------------------------------------------------------------------------

    async def _read(self) -> None:
        assert self._ws is not None
        detail = "connection closed by the executor"
        try:
            async for raw in self._ws:
                env, body = _decode(raw)
                if env is None or body is None:
                    log.warning("dropping an invalid message from the executor")
                    continue
                self._dispatch(env.type, body)
                if env.type is MessageType.STOP:
                    detail = "executor stopped the session"
                    break
        except ConnectionClosed as exc:
            detail = f"connection lost: {exc}"
        finally:
            if not self.closed:
                self.events.put_nowait(DisconnectEvent(detail))
            self._finish(detail)

    def _dispatch(self, mtype: MessageType, body: ProtoModel) -> None:
        if isinstance(body, FrameBody):
            self.frames.add(body)
        elif isinstance(body, ResultBody):
            if body.id in self._launches:
                self._launches.discard(body.id)
                if body.status is ResultStatus.SUCCEEDED and body.finished_us is not None:
                    # The launch replaced the screen: frames from before it are not evidence
                    # of the new page (the executor sends one captured after it first).
                    self.frames.set_floor(body.finished_us)
            if body.id in self._announced:
                self._early[body.id] = body
            _resolve(self._results.pop(body.id, None), body)
            readback = self._readbacks.get(body.id)
            if readback is not None and not readback.done():
                self._readbacks.pop(body.id, None)
        elif isinstance(body, ReadbackBody):
            _resolve(self._readbacks.get(body.id), body)
        elif isinstance(body, ApprovalReplyBody):
            _resolve(self._approvals.pop(body.command_id, None), body)
        elif isinstance(body, TakeoverBody):
            self.events.put_nowait(TakeoverEvent(body))
        elif isinstance(body, ErrorBody):
            log.warning("executor error %s: %s", body.code, body.detail)
            self.events.put_nowait(ProtocolErrorEvent(body))
        elif isinstance(body, StopBody):
            self.events.put_nowait(StopEvent(body))
        else:
            log.debug("ignoring %s from the executor", mtype)


def _resolve[T](fut: asyncio.Future[T] | None, value: T) -> None:
    if fut is not None and not fut.done():
        fut.set_result(value)


def _decode(raw: str | bytes) -> tuple[Envelope | None, ProtoModel | None]:
    try:
        env = Envelope.model_validate_json(raw)
        model = ENVELOPE_BODY_TYPES[env.type]
        return env, model.model_validate(env.body)
    except (ValidationError, KeyError, ValueError):
        return None, None


# --- reconnect --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReconnectPolicy:
    """How often and how fast to retry a lost or refused connection.

    Delays grow from ``base_delay_s`` by ``factor`` up to ``max_delay_s``; after ``attempts``
    failures the last error is raised.
    """

    attempts: int = 5
    base_delay_s: float = 0.2
    factor: float = 2.0
    max_delay_s: float = 2.0

    def delays(self) -> list[float]:
        """The waits before attempt 2, 3, ..."""
        out, delay = [], self.base_delay_s
        for _ in range(max(0, self.attempts - 1)):
            out.append(min(delay, self.max_delay_s))
            delay *= self.factor
        return out


async def connect_with_retry(
    make_client: Callable[[], ExecutorClient],
    policy: ReconnectPolicy = ReconnectPolicy(),
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> ExecutorClient:
    """Create and connect a fresh client, retrying per ``policy``."""
    last: ExecutorError | None = None
    for delay in [0.0, *policy.delays()]:
        if delay:
            await sleep(delay)
        client = make_client()
        try:
            await client.connect()
            return client
        except ExecutorError as exc:
            last = exc
            log.info("executor connect failed: %s", exc)
    assert last is not None
    raise last


def describe(hello: HelloBody) -> Mapping[str, Any]:
    """A short, loggable summary of an executor's ``hello``."""
    return {
        "target": hello.target,
        "executor_version": hello.executor_version,
        "displays": [f"{d.id} {d.width}x{d.height}@{d.scale}" for d in hello.displays],
        "commands": [str(c) for c in hello.commands],
    }
