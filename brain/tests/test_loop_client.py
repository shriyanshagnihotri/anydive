"""Tests for the C-1 executor client and frame cache (A-5.1)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from a5_mock_executor import build_mock, mock_executor

from anydive.loop.client import (
    DisconnectEvent,
    ExecutorClient,
    ExecutorDisconnected,
    ExecutorError,
    ReconnectPolicy,
    TakeoverEvent,
    choose_version,
    connect_with_retry,
)
from anydive.loop.frames import FrameCache
from anydive.proto import (
    CaptureOptions,
    Command,
    CommandState,
    CommandType,
    FrameBody,
    Image,
    ImageFormat,
    InspectArgs,
    InspectKind,
    ResultErrorCode,
    ResultStatus,
)

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)


def frame(fid: str, at_us: int = 1) -> FrameBody:
    return FrameBody(
        frame_id=fid,
        captured_at_us=at_us,
        display="main",
        width=10,
        height=10,
        hash=fid,
        image=Image(format=ImageFormat.PNG, data=""),
    )


def cmd(cid: str, ctype: CommandType, args: dict[str, object], **kw: object) -> Command:
    fields: dict[str, object] = {"batch": "b1", "revision": 1, "state": CommandState.READY}
    fields.update(kw)
    return Command(id=cid, type=ctype, args=args, **fields)  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock"))


# --- unit -------------------------------------------------------------------------------------


def test_choose_version_prefers_ours_then_highest_same_major() -> None:
    assert choose_version(["0.1", "0.2"], "0.1") == "0.1"
    assert choose_version(["0.3", "0.2"], "0.1") == "0.3"
    with pytest.raises(ExecutorError):
        choose_version(["1.0"], "0.1")


async def test_frame_cache_keeps_newest_and_wakes_waiters() -> None:
    cache = FrameCache(capacity=2)
    assert cache.latest() is None
    assert await cache.wait_newer(None, 0.01) is None
    waiter = asyncio.create_task(cache.wait_newer(None, 1.0))
    await asyncio.sleep(0)
    cache.add(frame("f1"))
    assert (await waiter) is not None
    cache.add(frame("f2"))
    cache.add(frame("f3"))
    assert cache.get("f1") is None
    assert [f.frame_id for f in cache.recent(5)] == ["f2", "f3"]
    assert (await cache.wait_newer("f2", 0.01)).frame_id == "f3"  # type: ignore[union-attr]
    assert await cache.wait_newer("f3", 0.01) is None
    assert cache.count == 3


def test_frame_cache_floor_drops_frames_from_before_a_launch() -> None:
    cache = FrameCache(capacity=8)
    cache.add(frame("old-page", 100))
    cache.add(frame("loading", 200))
    cache.set_floor(300)  # the launch finished at 300 us
    # Nothing newer yet: the newest frame stays, the rest go.
    assert [f.frame_id for f in cache.recent(5)] == ["loading"]
    cache.add(frame("new-page", 350))
    assert [f.frame_id for f in cache.recent(5)] == ["new-page"]
    cache.add(frame("next", 400))
    assert [f.frame_id for f in cache.recent(5)] == ["new-page", "next"]
    cache.set_floor(10)  # the floor never goes down
    cache.add(frame("late", 250))  # captured before the floor, but the newest: kept
    assert [f.frame_id for f in cache.recent(5)] == ["new-page", "next", "late"]


def test_reconnect_policy_delays_are_capped() -> None:
    assert ReconnectPolicy(attempts=5, base_delay_s=0.5, max_delay_s=1.5).delays() == [
        0.5,
        1.0,
        1.5,
        1.5,
    ]


async def test_connect_with_retry_gives_up_with_last_error() -> None:
    slept: list[float] = []

    async def fake_sleep(s: float) -> None:
        slept.append(s)

    def make() -> ExecutorClient:
        return ExecutorClient("ws://127.0.0.1:1/v0/session", CAPTURE, open_timeout=0.2)

    with pytest.raises(ExecutorError):
        await connect_with_retry(make, ReconnectPolicy(attempts=3), sleep=fake_sleep)
    assert slept == [0.2, 0.4]


# --- against the mock executor ----------------------------------------------------------------


async def test_session_runs_commands_and_inspect(mock_bin: Path, tmp_path: Path) -> None:
    async with mock_executor(mock_bin, tmp_path) as url:
        client = ExecutorClient(url, CAPTURE)
        hello = await client.connect()
        assert hello.target and client.version == "0.1"
        first = await client.frames.wait_newer(None, 2.0)
        assert first is not None and first.width == 1280
        click = cmd("c1", CommandType.CLICK, {"x": 10, "y": 10}, based_on_frame=first.frame_id)
        await client.announce(click)
        fut = await client.submit(click)
        result = await asyncio.wait_for(fut, 2)
        assert result.status is ResultStatus.SUCCEEDED
        readback = await client.inspect(InspectArgs(kind=InspectKind.TEXT))
        assert readback.payload == {"text": "fake screen"}
        stale = cmd("c2", CommandType.CLICK, {"x": 5, "y": 5}, batch="b2", based_on_frame="nope")
        result = await client.run(stale)
        assert result.error_code is ResultErrorCode.STALE_FRAME
        await client.close()
        assert client.closed


async def test_announced_command_skipped_by_a_halt_is_not_sent_again(
    mock_bin: Path, tmp_path: Path
) -> None:
    """A-6.9: after a batch halts, readying an announced command returns its skipped result
    instead of sending it again (which the executor rejects as duplicate_id)."""
    async with mock_executor(mock_bin, tmp_path) as url:
        client = ExecutorClient(url, CAPTURE)
        await client.connect()
        stale = cmd("h1", CommandType.CLICK, {"x": 5, "y": 5}, batch="bh", based_on_frame="nope")
        later = cmd("h2", CommandType.WAIT, {"ms": 0}, batch="bh")
        dropped = cmd("h3", CommandType.WAIT, {"ms": 0}, batch="bh")
        await client.announce(stale)
        await client.announce(later)
        await client.announce(dropped)
        first = await asyncio.wait_for(await client.submit(stale), 2)
        assert first.error_code is ResultErrorCode.STALE_FRAME
        for _ in range(100):  # the skip for the announced command follows the rejection
            if {"h2", "h3"} <= client._early.keys():
                break
            await asyncio.sleep(0.01)
        second = await asyncio.wait_for(await client.submit(later), 2)
        assert second.error_code is ResultErrorCode.BATCH_HALTED
        gone = await asyncio.wait_for(await client.withdraw(dropped), 2)
        assert gone.error_code is ResultErrorCode.BATCH_HALTED
        await client.close()


async def test_takeover_is_reported_and_resume_lifts_it(mock_bin: Path, tmp_path: Path) -> None:
    script = {"triggers": [{"on": {"command": "w1"}, "do": [{"op": "takeover", "kind": "mouse"}]}]}
    async with mock_executor(mock_bin, tmp_path, script) as url:
        client = ExecutorClient(url, CAPTURE)
        await client.connect()
        await client.send_instruction(1, "text")  # type: ignore[arg-type]
        wait = await client.submit(cmd("w1", CommandType.WAIT, {"ms": 300}))
        press = await client.submit(cmd("p1", CommandType.PRESS, {"keys": ["a"]}))
        event = await asyncio.wait_for(client.events.get(), 2)
        assert isinstance(event, TakeoverEvent)
        assert (await wait).error_code is ResultErrorCode.TAKEOVER
        assert (await press).error_code is ResultErrorCode.TAKEOVER
        await client.send_resume(2)
        ok = await client.run(cmd("p2", CommandType.PRESS, {"keys": ["b"]}, batch="b2", revision=2))
        assert ok.status is ResultStatus.SUCCEEDED
        await client.close()


async def test_disconnect_fails_pending_and_reconnect_starts_new_session(
    mock_bin: Path, tmp_path: Path
) -> None:
    script = {"triggers": [{"on": {"command": "w1"}, "do": [{"op": "disconnect"}]}]}
    async with mock_executor(mock_bin, tmp_path, script) as url:
        client = ExecutorClient(url, CAPTURE)
        await client.connect()
        fut = await client.submit(cmd("w1", CommandType.WAIT, {"ms": 200}))
        with pytest.raises(ExecutorDisconnected):
            await asyncio.wait_for(fut, 3)
        event = await asyncio.wait_for(client.events.get(), 1)
        assert isinstance(event, DisconnectEvent)
        assert client.closed
        with pytest.raises(ExecutorDisconnected):
            await client.submit(cmd("w2", CommandType.WAIT, {"ms": 1}))
        fresh = await connect_with_retry(lambda: ExecutorClient(url, CAPTURE))
        assert fresh.session_id != client.session_id
        await fresh.close()
