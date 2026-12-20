"""A-8.2 frame recording: only with ANYDIVE_RECORD, only executor frames, capped, images only."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.config import load_config
from anydive.loop import Budgets, LoopTimings, run_task
from anydive.proto import FrameBody, Image, ImageFormat, TraceEvent, TraceKind
from anydive.trace import SqliteTraceSink, load_trace, show_run
from anydive.trace.recorder import FrameRecorder, RecordingFrameCache

PIXELS = b"synthetic-not-a-screen" * 10


def frame(fid: str, data: bytes = PIXELS, fmt: ImageFormat = ImageFormat.PNG) -> FrameBody:
    return FrameBody(
        frame_id=fid,
        captured_at_us=1,
        display="main",
        width=2,
        height=2,
        hash="00",
        image=Image(format=fmt, data=base64.b64encode(data).decode()),
    )


def row(fid: str) -> TraceEvent:
    return TraceEvent(
        run_id="r",
        kind=TraceKind.FRAME,
        row={
            "frame_id": fid,
            "captured_at_us": 1,
            "display": "main",
            "width": 2,
            "height": 2,
            "hash": "00",
        },
    )


def test_recorder_writes_decoded_images_and_names_them_safely(tmp_path: Path) -> None:
    rec = FrameRecorder(tmp_path)
    assert rec.save(frame("f1")) == "frames/f1.png"
    assert rec.save(frame("f1")) == "frames/f1.png"  # once per frame
    odd = rec.save(frame("../../etc/passwd", fmt=ImageFormat.JPEG))
    assert odd is not None and odd.startswith("frames/f-") and odd.endswith(".jpg")
    rec.close()
    assert (tmp_path / "frames" / "f1.png").read_bytes() == PIXELS
    assert sorted(p.parent for p in tmp_path.rglob("*.*")) == [tmp_path / "frames"] * 2


def test_recorder_stops_at_its_cap(tmp_path: Path) -> None:
    rec = FrameRecorder(tmp_path, max_bytes=len(PIXELS) * 2)
    assert rec.save(frame("a")) and rec.save(frame("b"))
    assert rec.save(frame("c")) is None and rec.capped
    rec.close()
    assert rec.save(frame("d")) is None
    assert {p.name for p in (tmp_path / "frames").iterdir()} == {"a.png", "b.png"}


def test_recording_cache_records_then_caches(tmp_path: Path) -> None:
    rec = FrameRecorder(tmp_path)
    cache = RecordingFrameCache(rec, capacity=2)
    cache.add(frame("f1"))
    assert cache.latest() is not None and rec.path_for("f1") == "frames/f1.png"
    rec.close()


async def test_store_fills_stored_path_only_for_recorded_frames(tmp_path: Path) -> None:
    sink = SqliteTraceSink.for_run(tmp_path / "runs", "r", record=True)
    assert sink.recorder is not None
    sink.recorder.save(frame("f1"))
    await sink.write(row("f1"))
    await sink.write(row("f2"))
    await sink.aclose()
    frames = load_trace("r", tmp_path).frames
    assert [f.stored_path for f in frames] == ["frames/f1.png", None]
    assert (tmp_path / "runs" / "r" / "frames" / "f1.png").is_file()


def test_no_recorder_without_record(tmp_path: Path) -> None:
    sink = SqliteTraceSink.for_run(tmp_path / "runs", "r")
    assert sink.recorder is None
    sink.close()
    assert not (tmp_path / "runs" / "r" / "frames").exists()


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-rec"))


@pytest.mark.parametrize("record", [True, False])
async def test_run_task_records_frames_only_when_asked(
    mock_bin: Path, tmp_path: Path, record: bool
) -> None:
    env = {"ANYDIVE_HOME": str(tmp_path)} | ({"ANYDIVE_RECORD": "1"} if record else {})
    provider = ScriptedProvider(
        turn(("t1", "key", {"text": "Return"})),
        turn(("t2", "finish", {"outcome": "impossible", "reason": "done"})),
    )
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await asyncio.wait_for(
            run_task(
                "Press return",
                load_config(env=env),
                executor_url=url,
                provider=provider,
                time_limit_s=30,
                budgets=Budgets(max_steps=5),
                timings=LoopTimings(settle_s=0.1),
            ),
            30,
        )
    run_dir = tmp_path / "runs" / outcome.run_id
    trace = load_trace(outcome.run_id, tmp_path)
    assert trace.frames
    stored = [f.stored_path for f in trace.frames if f.stored_path]
    if record:
        assert stored and all((run_dir / p).is_file() for p in stored)
        assert show_run(outcome.run_id, tmp_path).frames_stored == len(stored)
    else:
        assert not stored and not (run_dir / "frames").exists()
    # images only: no audio or other files in the run directory
    names = {p.suffix for p in run_dir.rglob("*") if p.is_file()}
    assert names <= {".db", ".db-wal", ".db-shm", ".png", ".jpg", ".webp", ".img", ""}


async def test_run_task_records_through_a_caller_supplied_store(
    mock_bin: Path, tmp_path: Path
) -> None:
    from anydive.cli.progress import TeeSink

    store = SqliteTraceSink.for_run(tmp_path / "runs", "own", record=True)
    seen: list[TraceKind] = []
    provider = ScriptedProvider(
        turn(("t1", "key", {"text": "Return"})),
        turn(("t2", "finish", {"outcome": "impossible", "reason": "done"})),
    )
    async with mock_executor(mock_bin, tmp_path) as url:
        await asyncio.wait_for(
            run_task(
                "Press return",
                load_config(env={"ANYDIVE_HOME": str(tmp_path)}),
                executor_url=url,
                provider=provider,
                run_id="own",
                trace=TeeSink([store], [lambda e: seen.append(e.kind)]),
                recorder=store.recorder,
                time_limit_s=30,
                budgets=Budgets(max_steps=5),
                timings=LoopTimings(settle_s=0.1),
            ),
            30,
        )
    await store.aclose()
    assert TraceKind.COMMAND in seen
    stored = [f.stored_path for f in load_trace("own", tmp_path).frames if f.stored_path]
    assert stored and all((tmp_path / "runs" / "own" / p).is_file() for p in stored)


@pytest.mark.parametrize("record", [True, False])
async def test_run_task_with_a_trace_file_records_frames_beside_it(
    mock_bin: Path, tmp_path: Path, record: bool
) -> None:
    # The bench writes JSON-lines traces; ANYDIVE_RECORD=1 keeps frames next to them.
    env = {"ANYDIVE_HOME": str(tmp_path)} | ({"ANYDIVE_RECORD": "1"} if record else {})
    trace_path = tmp_path / "bench" / "r1" / "trace.jsonl"
    provider = ScriptedProvider(
        turn(("t1", "key", {"text": "Return"})),
        turn(("t2", "finish", {"outcome": "impossible", "reason": "done"})),
    )
    async with mock_executor(mock_bin, tmp_path) as url:
        await asyncio.wait_for(
            run_task(
                "Press return",
                load_config(env=env),
                executor_url=url,
                provider=provider,
                run_id="r1",
                trace_path=trace_path,
                time_limit_s=30,
                budgets=Budgets(max_steps=5),
                timings=LoopTimings(settle_s=0.1),
            ),
            30,
        )
    frames = list((trace_path.parent / "frames").glob("*.png"))
    assert bool(frames) is record
