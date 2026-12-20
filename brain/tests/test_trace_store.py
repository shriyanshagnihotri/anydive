"""A-8.1 SQLite trace store: round trip, ordering, non-blocking writes, default sink."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path

import pytest
from a8_trace_fixtures import RUN, synthetic_run

from anydive.proto import TraceEvent, TraceKind
from anydive.trace import DB_NAME, SqliteTraceSink, load_trace, read_events, run_dir


async def write_all(path: Path, events: list[TraceEvent]) -> None:
    sink = SqliteTraceSink(path)
    for e in events:
        await sink.write(e)
    await sink.aclose()


async def test_round_trip_keeps_every_row_in_order(tmp_path: Path) -> None:
    events = synthetic_run()
    db = tmp_path / DB_NAME
    await write_all(db, events)
    back = list(read_events(db))
    # one run row (its final state) first, then everything else in written order
    assert back[0].kind is TraceKind.RUN
    assert back[0].row["outcome"] == "failure"
    assert [e for e in back if e.kind is not TraceKind.RUN] == [
        e for e in events if e.kind is not TraceKind.RUN
    ]


async def test_typed_columns_are_queryable(tmp_path: Path) -> None:
    db = tmp_path / DB_NAME
    await write_all(db, synthetic_run())
    with sqlite3.connect(db) as conn:
        roles = conn.execute(
            "SELECT role, count(*), sum(cost_usd) FROM model_calls GROUP BY role ORDER BY role"
        ).fetchall()
        outcome = conn.execute("SELECT outcome FROM runs WHERE run_id = ?", (RUN,)).fetchone()
        joined = conn.execute(
            "SELECT c.type, r.status FROM commands c JOIN results r ON r.id = c.id "
            "WHERE c.id = 'c3'"
        ).fetchone()
    assert [(r, n) for r, n, _ in roles] == [("easy", 1), ("judge", 1), ("planner", 1)]
    assert outcome == ("failure",)
    assert joined == ("text", "succeeded")


async def test_load_trace_matches_the_jsonl_form(tmp_path: Path) -> None:
    events = synthetic_run()
    db = tmp_path / "a" / DB_NAME
    await write_all(db, events)
    jsonl = tmp_path / "b" / "trace.jsonl"
    jsonl.parent.mkdir()
    jsonl.write_text("".join(e.to_json() + "\n" for e in events))
    from_db, from_jsonl = load_trace(db), load_trace(jsonl)
    assert from_db.run == from_jsonl.run
    assert from_db.commands == from_jsonl.commands
    assert from_db.model_calls == from_jsonl.model_calls
    assert from_db.checks == from_jsonl.checks


async def test_writes_do_not_block_the_loop(tmp_path: Path) -> None:
    sink = SqliteTraceSink(tmp_path / DB_NAME)
    events = synthetic_run() * 200
    t0 = time.perf_counter()
    for e in events:
        await sink.write(e)
    per_event_ms = (time.perf_counter() - t0) * 1000 / len(events)
    await sink.aclose()
    assert per_event_ms < 2.0  # C-7/A-8 acceptance: under 2 ms per event at the loop
    assert sink.dropped == 0 and sink.failed == 0


async def test_a_full_queue_drops_and_counts(tmp_path: Path) -> None:
    sink = SqliteTraceSink(tmp_path / DB_NAME, max_queue=0)
    await sink.write(synthetic_run()[0])
    assert sink.dropped == 1
    sink.close()


async def test_flush_makes_rows_visible_and_close_is_idempotent(tmp_path: Path) -> None:
    sink = SqliteTraceSink(tmp_path / DB_NAME)
    for e in synthetic_run()[:3]:
        sink.put(e)
    assert sink.flush()
    assert len(list(read_events(tmp_path / DB_NAME))) == 3
    sink.close()
    sink.close()
    with pytest.raises(ValueError, match="closed"):
        sink.put(synthetic_run()[0])


async def test_reopening_appends_after_existing_rows(tmp_path: Path) -> None:
    db = tmp_path / DB_NAME
    events = synthetic_run()
    await write_all(db, events[:5])
    await write_all(db, events[5:])
    back = [e for e in read_events(db) if e.kind is not TraceKind.RUN]
    assert back == [e for e in events if e.kind is not TraceKind.RUN]


def test_run_dir_rejects_unsafe_ids(tmp_path: Path) -> None:
    assert run_dir(tmp_path, "abc-1.2_x") == tmp_path / "abc-1.2_x"
    for bad in ("../x", "a/b", "", ".hidden", "a..b"):
        with pytest.raises(ValueError):
            run_dir(tmp_path, bad)


async def test_concurrent_writers_from_tasks(tmp_path: Path) -> None:
    sink = SqliteTraceSink(tmp_path / DB_NAME)
    events = synthetic_run()

    async def burst() -> None:
        for e in events[1:-1]:
            await sink.write(e)
            await asyncio.sleep(0)

    await asyncio.gather(*(burst() for _ in range(5)))
    await sink.aclose()
    assert len(list(read_events(tmp_path / DB_NAME))) == 5 * (len(events) - 2)
