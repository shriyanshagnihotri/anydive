"""Frame recording for ``ANYDIVE_RECORD=1`` (A-8.2, D-11).

Only frames the executor sent are stored, so capture exclusions hold: the executor never captures
excluded windows (C-8 ``exclude_from_capture``; the overlay and the mic pill are excluded at the
source), and nothing here takes its own screenshot. Only images are stored; there is no audio
path. A run stops recording once its frames reach ``max_bytes`` (logged once); frame rows after
that carry no ``stored_path``.

``save`` is called on the event loop when a frame arrives. It only checks the cap and queues the
image; one thread decodes and writes the files.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import queue
import re
import threading
from pathlib import Path
from typing import Final

from anydive.loop.frames import FrameCache
from anydive.proto import FrameBody

__all__ = ["DEFAULT_MAX_BYTES", "FRAMES_DIR", "FrameRecorder", "RecordingFrameCache"]

log = logging.getLogger(__name__)

#: Subdirectory of the run directory holding recorded frames (C-7).
FRAMES_DIR: Final = "frames"
#: Per-run cap on recorded frame bytes.
DEFAULT_MAX_BYTES: Final = 256 * 1024 * 1024

_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_EXT: Final = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp"}


def _file_name(frame: FrameBody) -> str:
    fid = frame.frame_id
    stem = (
        fid
        if _SAFE_ID.fullmatch(fid) and ".." not in fid
        else ("f-" + hashlib.sha256(fid.encode()).hexdigest()[:24])
    )
    return f"{stem}.{_EXT.get(str(frame.image.format), 'img')}"


class FrameRecorder:
    """Writes a run's frames to ``<run_dir>/frames/`` up to ``max_bytes``."""

    def __init__(self, run_dir: Path, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.run_dir = run_dir
        self.max_bytes = max_bytes
        self.bytes_queued = 0
        self.capped = False
        self.failed = 0
        self._paths: dict[str, str] = {}
        self._queue: queue.SimpleQueue[tuple[Path, str] | None] = queue.SimpleQueue()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="anydive-frames", daemon=True)
        self._thread.start()

    def save(self, frame: FrameBody) -> str | None:
        """Queue ``frame`` for writing; return its path relative to the run directory, or None
        when recording is closed or over its cap. Never blocks and never raises."""
        if self._closed:
            return None
        known = self._paths.get(frame.frame_id)
        if known is not None:
            return known
        data = frame.image.data
        size = len(data) * 3 // 4 - (len(data) - len(data.rstrip("=")))  # decoded bytes
        if self.bytes_queued + size > self.max_bytes:
            if not self.capped:
                log.warning("frame recording stopped: %d bytes cap reached", self.max_bytes)
            self.capped = True
            return None
        rel = f"{FRAMES_DIR}/{_file_name(frame)}"
        self.bytes_queued += size
        self._paths[frame.frame_id] = rel
        self._queue.put((self.run_dir / rel, frame.image.data))
        return rel

    def path_for(self, frame_id: str) -> str | None:
        """The stored path of a frame saved earlier, else None."""
        return self._paths.get(frame_id)

    def close(self, timeout: float = 10.0) -> None:
        """Write what is queued (up to ``timeout``) and stop."""
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join(timeout)

    def _run(self) -> None:
        (self.run_dir / FRAMES_DIR).mkdir(parents=True, exist_ok=True)
        while (item := self._queue.get()) is not None:
            path, data = item
            try:
                path.write_bytes(base64.b64decode(data, validate=True))
            except (OSError, binascii.Error, ValueError):
                if self.failed == 0:
                    log.exception("could not write frame %s", path.name)
                self.failed += 1


class RecordingFrameCache(FrameCache):
    """A session's frame cache that also hands every arriving frame to a recorder."""

    def __init__(self, recorder: FrameRecorder, capacity: int = 64) -> None:
        super().__init__(capacity)
        self._recorder = recorder

    def add(self, frame: FrameBody) -> None:
        """Record, then cache as usual."""
        self._recorder.save(frame)
        super().add(frame)
