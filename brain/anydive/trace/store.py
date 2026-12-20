"""SQLite trace store (A-8.1): a ``TraceSink`` whose writes never block the loop.

``write`` only puts the event on a thread-safe queue (a few microseconds). One writer thread
owns the SQLite connection, takes everything queued, inserts it in one transaction and commits.
A full queue drops the event and counts it; a failing insert is logged once and counted. Neither
ever reaches the loop.

Layout: ``anydive.trace.schema``. Reading: :func:`read_events`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import re
import sqlite3
import threading
from collections.abc import Iterator, Mapping
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from anydive.proto import TraceEvent, TraceKind
from anydive.trace.schema import COLUMNS, DDL, SCHEMA_VERSION, TABLES

if TYPE_CHECKING:  # the recorder imports the loop, which imports this module
    from anydive.trace.recorder import FrameRecorder

__all__ = [
    "DB_NAME",
    "SqliteTraceSink",
    "check_run_id",
    "read_events",
    "run_dir",
]

log = logging.getLogger(__name__)

#: File name of the store inside a run directory (C-7).
DB_NAME: Final = "trace.db"
#: Events queued beyond this are dropped (and counted) rather than grow memory without bound.
MAX_QUEUE: Final = 100_000
#: Rows inserted per transaction at most.
_BATCH: Final = 512

_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def check_run_id(run_id: str) -> str:
    """Return ``run_id`` if it is safe as a directory name, else raise ``ValueError``."""
    if not _RUN_ID.fullmatch(run_id) or ".." in run_id:
        raise ValueError(f"run id {run_id!r} is not usable as a directory name")
    return run_id


def run_dir(runs_dir: Path, run_id: str) -> Path:
    """``<runs_dir>/<run_id>`` (C-7: ``$ANYDIVE_HOME/runs/<run_id>/``)."""
    return runs_dir / check_run_id(run_id)


class _Flush:
    """Queue marker: the writer sets ``done`` once everything before it is committed."""

    def __init__(self) -> None:
        self.done = threading.Event()


_Item = TraceEvent | _Flush | None


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(value, bool):  # pragma: no cover - bool is an int above
        return int(value)
    return json.dumps(value, default=str, sort_keys=True)


def _insert_sql(kind: TraceKind) -> str:
    table = TABLES[kind]
    cols = ["seq", "run_id", *[c for c in COLUMNS[kind] if c != "run_id"], "row_json"]
    names = ", ".join(f'"{c}"' for c in cols)
    marks = ", ".join("?" for _ in cols)
    sql = f'INSERT INTO "{table}" ({names}) VALUES ({marks})'  # noqa: S608 - fixed names
    if kind is TraceKind.RUN:
        updates = ", ".join(f'"{c}" = excluded."{c}"' for c in cols if c not in {"seq", "run_id"})
        sql += f' ON CONFLICT ("run_id") DO UPDATE SET {updates}'
    return sql


_INSERT: Final[Mapping[TraceKind, str]] = {k: _insert_sql(k) for k in TABLES}


def _params(seq: int, event: TraceEvent) -> tuple[Any, ...]:
    row = event.row
    cols = [c for c in COLUMNS[event.kind] if c != "run_id"]
    row_json = json.dumps(row, default=str, separators=(",", ":"))
    return (seq, event.run_id, *[_cell(row.get(c)) for c in cols], row_json)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _init(conn: sqlite3.Connection) -> int:
    """Create the schema if needed; return the next free ``seq``."""
    conn.executescript(DDL)
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    best = 0
    for table in TABLES.values():
        (m,) = conn.execute(f'SELECT max("seq") FROM "{table}"').fetchone()  # noqa: S608
        best = max(best, m or 0)
    return best + 1


class SqliteTraceSink:
    """C-6 ``TraceSink`` storing C-7 rows in SQLite (A-8.1).

    ``write`` never blocks: it queues the event for a writer thread. Call :meth:`close` (or
    :meth:`aclose`) at the end of the run to commit what is queued; :meth:`flush` waits until
    everything queued so far is committed (for readers in the same process and for tests).
    """

    def __init__(
        self, path: Path, *, max_queue: int = MAX_QUEUE, recorder: FrameRecorder | None = None
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        #: Stores frame images when recording is on (A-8.2); frame rows get its ``stored_path``.
        self.recorder = recorder
        self.dropped = 0
        self.failed = 0
        self._max = max_queue
        self._queue: queue.SimpleQueue[_Item] = queue.SimpleQueue()
        self._closed = False
        self._conn = _connect(path)
        self._seq = _init(self._conn)
        self._thread = threading.Thread(target=self._run, name="anydive-trace-db", daemon=True)
        self._thread.start()

    @classmethod
    def for_run(
        cls,
        runs_dir: Path,
        run_id: str,
        *,
        record: bool = False,
        max_frame_bytes: int | None = None,
    ) -> SqliteTraceSink:
        """The store of one run: ``<runs_dir>/<run_id>/trace.db``, with a frame recorder for
        ``<runs_dir>/<run_id>/frames/`` when ``record`` (``ANYDIVE_RECORD=1``)."""
        directory = run_dir(runs_dir, run_id)
        recorder = None
        if record:
            from anydive.trace.recorder import DEFAULT_MAX_BYTES, FrameRecorder

            recorder = FrameRecorder(directory, max_bytes=max_frame_bytes or DEFAULT_MAX_BYTES)
        return cls(directory / DB_NAME, recorder=recorder)

    # --- TraceSink ----------------------------------------------------------------------------

    async def write(self, event: TraceEvent) -> None:
        """Queue one event. Never blocks; drops (and counts) when the queue is full."""
        self.put(event)

    def put(self, event: TraceEvent) -> None:
        """Synchronous form of :meth:`write`. Raises ``ValueError`` after :meth:`close`."""
        if self._closed:
            raise ValueError("trace store is closed")
        if self._queue.qsize() >= self._max:
            self.dropped += 1
            return
        if self.recorder is not None and event.kind is TraceKind.FRAME:
            stored = self.recorder.path_for(str(event.row.get("frame_id")))
            if stored is not None and not event.row.get("stored_path"):
                event = TraceEvent(
                    run_id=event.run_id, kind=event.kind, row=event.row | {"stored_path": stored}
                )
        self._queue.put(event)

    # --- lifecycle ----------------------------------------------------------------------------

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until every event queued before this call is committed. False on timeout."""
        if self._closed:
            return True
        marker = _Flush()
        self._queue.put(marker)
        return marker.done.wait(timeout)

    def close(self, timeout: float = 5.0) -> None:
        """Commit what is queued (up to ``timeout``) and close the database."""
        if self._closed:
            return
        self._closed = True
        if self.recorder is not None:
            self.recorder.close(timeout)
        self._queue.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning(
                "trace store did not drain in %.1f s; %s may be incomplete", timeout, self.path
            )
            return
        self._conn.close()
        if self.dropped or self.failed:
            log.warning(
                "trace store %s: %d rows dropped, %d failed", self.path, self.dropped, self.failed
            )

    async def aclose(self, drain_s: float = 5.0) -> None:
        """:meth:`close` without blocking the event loop."""
        await asyncio.to_thread(self.close, drain_s)

    # --- writer thread ------------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            first = self._queue.get()
            batch: list[_Item] = [first]
            while len(batch) < _BATCH and first is not None:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            events = [e for e in batch if isinstance(e, TraceEvent)]
            if events:
                self._insert(events)
            for item in batch:
                if isinstance(item, _Flush):
                    item.done.set()
            if any(item is None for item in batch):
                return

    def _insert(self, events: list[TraceEvent]) -> None:
        try:
            self._conn.execute("BEGIN")
            for event in events:
                self._conn.execute(_INSERT[event.kind], _params(self._seq, event))
                self._seq += 1
            self._conn.execute("COMMIT")
        except sqlite3.Error:
            if self.failed == 0:
                log.exception("trace store %s: insert failed; rows are lost", self.path)
            self.failed += len(events)
            try:
                self._conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass


def read_events(path: Path) -> Iterator[TraceEvent]:
    """Every event of a store in the order it was written; one row per run, holding its last
    state, comes first. Rows are as the loop sent them (no validation of ``row``)."""
    uri = f"file:{path.resolve()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        parts = " UNION ALL ".join(
            f"SELECT seq, run_id, '{kind.value}', row_json FROM \"{table}\""  # noqa: S608
            for kind, table in TABLES.items()
        )
        rows = conn.execute(f"SELECT * FROM ({parts}) ORDER BY 1").fetchall()  # noqa: S608
    runs = [r for r in rows if r[2] == TraceKind.RUN.value]
    rest = [r for r in rows if r[2] != TraceKind.RUN.value]
    for _seq, run_id, kind, row_json in runs + rest:
        yield TraceEvent(run_id=run_id, kind=TraceKind(kind), row=json.loads(row_json))
