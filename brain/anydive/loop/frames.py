"""Frame cache for one executor session (A-5.1).

Frames arrive only when the screen changed (C-1). The cache keeps the newest ``capacity`` frames
by id, so a command's ``based_on_frame`` can be looked up and the loop can wait for a frame newer
than the one the planner last saw. Frames live in memory only (D-11).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict

from anydive.proto import FrameBody

__all__ = ["FrameCache"]


class FrameCache:
    """The newest frames of one session, oldest first."""

    def __init__(self, capacity: int = 8) -> None:
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self._capacity = capacity
        self._frames: OrderedDict[str, FrameBody] = OrderedDict()
        self._count = 0
        self._changed = asyncio.Event()

    def __len__(self) -> int:
        return len(self._frames)

    @property
    def count(self) -> int:
        """How many frames were added since the cache was created."""
        return self._count

    def add(self, frame: FrameBody) -> None:
        """Store a frame as the newest one and wake waiters."""
        self._frames.pop(frame.frame_id, None)
        self._frames[frame.frame_id] = frame
        while len(self._frames) > self._capacity:
            self._frames.popitem(last=False)
        self._count += 1
        self._changed.set()
        self._changed = asyncio.Event()

    def latest(self) -> FrameBody | None:
        """The newest frame, or None before the first one."""
        if not self._frames:
            return None
        return next(reversed(self._frames.values()))

    def get(self, frame_id: str) -> FrameBody | None:
        """A cached frame by id."""
        return self._frames.get(frame_id)

    def recent(self, n: int) -> tuple[FrameBody, ...]:
        """Up to ``n`` newest frames, oldest first."""
        if n <= 0:
            return ()
        return tuple(self._frames.values())[-n:]

    async def wait_newer(self, frame_id: str | None, within_s: float) -> FrameBody | None:
        """Wait until the newest frame is not ``frame_id``; return it, or None on timeout.

        With ``frame_id`` None this waits for the first frame. Returns at once when a newer frame
        is already cached.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + within_s
        while True:
            latest = self.latest()
            if latest is not None and latest.frame_id != frame_id:
                return latest
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except TimeoutError:
                return None
