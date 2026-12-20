"""``VoiceSession``: the C-6 ``VoiceFront`` on top of the voice helper (ADR-0014).

It turns the helper's final transcripts into ``InstructionEvent`` values with ``source`` voice,
and text typed in the summon prompt (``typed``, ADR-0013) into ones with ``source`` text:
- when no run is active, a final utterance is a new instruction;
- during a run, it is a revision: the current instruction plus what the user then said.

Fillers ("um", "uh") are dropped. Everything else the helper says (partials, levels, state and
errors) goes to an optional ``on_message`` callback, for a terminal or UI to show.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator, Callable
from types import TracebackType
from typing import Any

from anydive.interfaces import InstructionEvent
from anydive.proto import InstructionSource
from anydive.voice.helper import HelperLink

__all__ = ["VoiceSession", "compose_revision", "is_filler"]

log = logging.getLogger(__name__)

_FILLERS = frozenset({"um", "uh", "uhm", "umm", "er", "erm", "ah", "eh", "hm", "hmm", "mm", "mhm"})


def is_filler(text: str) -> bool:
    """True when ``text`` has no words other than hesitation sounds."""
    words = re.findall(r"[a-z']+", text.lower())
    return all(word in _FILLERS for word in words)


def compose_revision(current: str, said: str) -> str:
    """The instruction after a spoken correction: the old one plus what the user then said."""
    return f'{current}\n\nThe user then said: "{said.strip()}"'


def run_label(text: str, limit: int = 40) -> str:
    """A short name for the pill: the first line of the instruction, cut."""
    first = text.strip().splitlines()[0] if text.strip() else ""
    return first if len(first) <= limit else first[: limit - 1] + "…"


class VoiceSession:
    """A ``VoiceFront``. Use as an async context manager; it owns the helper link."""

    def __init__(
        self,
        link: HelperLink,
        *,
        on_message: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._link = link
        self._on_message = on_message
        self._queue: asyncio.Queue[InstructionEvent] = asyncio.Queue()
        self._reader: asyncio.Task[None] | None = None
        self._current: str | None = None
        self._revision = 0
        self.ready: dict[str, Any] | None = None
        self.errors: list[dict[str, Any]] = []
        self.ended = asyncio.Event()

    async def __aenter__(self) -> VoiceSession:
        self._reader = asyncio.create_task(self._read())
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Stops the helper and the reader."""
        reader, self._reader = self._reader, None
        await self._link.close()
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader

    # --- VoiceFront ---------------------------------------------------------------------------

    async def instructions(self) -> AsyncIterator[InstructionEvent]:
        """Each spoken instruction or revision, in order. Safe to cancel and call again."""
        while True:
            yield await self._queue.get()

    # --- run state ----------------------------------------------------------------------------

    async def set_running(self, instruction: str | None) -> None:
        """Tells the session (and the pill) that a run started with ``instruction`` or ended."""
        self._current = instruction
        if instruction is None:
            await self._link.send({"cmd": "run", "state": "idle"})
        else:
            label = run_label(instruction)
            await self._link.send({"cmd": "run", "state": "running", "label": label})

    @property
    def running(self) -> bool:
        """True between ``set_running(text)`` and ``set_running(None)``."""
        return self._current is not None

    # --- helper messages ----------------------------------------------------------------------

    async def _read(self) -> None:
        try:
            async for message in self._link.messages():
                await self._handle(message)
        finally:
            self.ended.set()

    async def _handle(self, message: dict[str, Any]) -> None:
        kind = message.get("event")
        if kind == "ready":
            self.ready = message
        elif kind == "error":
            self.errors.append(message)
            log.warning("voice: %s: %s", message.get("code"), message.get("detail"))
        if self._on_message is not None:
            self._on_message(message)
        if kind not in ("final", "typed"):
            return
        said = str(message.get("text") or "").strip()
        if not said or is_filler(said):
            return
        if self._current is not None:
            text = compose_revision(self._current, said)
            self._current = text
            kind_sent = "revision"
        else:
            text = said
            kind_sent = "instruction"
        self._revision += 1
        source = InstructionSource.TEXT if kind == "typed" else InstructionSource.VOICE
        await self._queue.put(InstructionEvent(self._revision, source, text))
        await self._link.send(
            {"cmd": "sent", "utterance": message.get("utterance"), "as": kind_sent}
        )
