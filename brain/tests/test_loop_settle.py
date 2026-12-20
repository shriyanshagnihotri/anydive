"""A-6.7: the loop's settle wait after a turn. No executor: a stub client with a frame cache."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from a5_planner_helpers import ScriptedProvider, frame, turn

from anydive.interfaces import Observation, TaskState
from anydive.loop import AgentLoop, LoopTimings
from anydive.loop.agent import _Turn
from anydive.loop.frames import FrameCache
from anydive.planner.claude import ClaudePlanner
from anydive.proto import (
    Command,
    CommandState,
    CommandType,
    ResultBody,
    ResultErrorCode,
    ResultStatus,
)

SETTLE_S = 0.3


class StubClient:
    def __init__(self, captured_at_us: int) -> None:
        self.frames = FrameCache(8)
        self.frames.add(frame("f1").model_copy(update={"captured_at_us": captured_at_us}))

    def latest_frame(self) -> Any:
        return self.frames.latest()


def done(command_id: str, finished_us: int | None, ok: bool = True) -> asyncio.Future[ResultBody]:
    fut: asyncio.Future[ResultBody] = asyncio.get_running_loop().create_future()
    if ok:
        body = ResultBody(
            id=command_id,
            status=ResultStatus.SUCCEEDED,
            started_us=0 if finished_us is not None else None,
            finished_us=finished_us,
            held_modifiers=[],
        )
    else:
        body = ResultBody(
            id=command_id,
            status=ResultStatus.REJECTED,
            error_code=ResultErrorCode.STALE_FRAME,
            held_modifiers=[],
        )
    fut.set_result(body)
    return fut


def command(cid: str, kind: CommandType) -> Command:
    return Command(id=cid, batch="b1", revision=1, state=CommandState.READY, type=kind, args={})


async def settle(
    client: StubClient, *commands: tuple[Command, asyncio.Future[ResultBody]]
) -> float:
    loop = AgentLoop(
        ClaudePlanner(ScriptedProvider(), "m"),
        lambda: None,  # type: ignore[arg-type,return-value]
        timings=LoopTimings(settle_s=SETTLE_S),
    )
    turn = _Turn(commands=list(commands))
    started = time.monotonic()
    await loop._settle(client, turn)  # type: ignore[arg-type]
    return time.monotonic() - started


async def test_no_wait_after_reads_and_waits_only() -> None:
    client = StubClient(captured_at_us=10)
    took = await settle(
        client,
        (command("c1", CommandType.INSPECT), done("c1", 500)),
        (command("c2", CommandType.WAIT), done("c2", 900)),
    )
    assert took < SETTLE_S / 3


async def test_no_wait_when_a_frame_after_the_last_action_is_already_here() -> None:
    client = StubClient(captured_at_us=1_000)
    took = await settle(
        client,
        (command("c1", CommandType.CLICK), done("c1", 900)),
        (command("c2", CommandType.WAIT), done("c2", 5_000)),  # a wait does not change the screen
    )
    assert took < SETTLE_S / 3


async def test_waits_for_a_newer_frame_when_none_followed_the_action() -> None:
    client = StubClient(captured_at_us=800)
    took = await settle(client, (command("c1", CommandType.CLICK), done("c1", 900)))
    assert took >= SETTLE_S * 0.9


async def test_a_frame_from_before_the_change_does_not_end_the_wait() -> None:
    client = StubClient(captured_at_us=800)

    async def frames() -> None:
        await asyncio.sleep(0.05)
        client.frames.add(frame("f2", "bb").model_copy(update={"captured_at_us": 850}))
        await asyncio.sleep(0.05)
        client.frames.add(frame("f3", "cc").model_copy(update={"captured_at_us": 950}))

    feeder = asyncio.create_task(frames())
    took = await settle(client, (command("c1", CommandType.CLICK), done("c1", 900)))
    await feeder
    assert 0.08 <= took < SETTLE_S
    assert client.latest_frame().frame_id == "f3"


async def test_no_frame_at_all_ends_the_wait_after_settle_s() -> None:
    # frames come only on change: none for settle_s means the click changed nothing visible
    client = StubClient(captured_at_us=800)
    took = await settle(client, (command("c1", CommandType.CLICK), done("c1", 900)))
    assert SETTLE_S * 0.9 <= took < SETTLE_S + 0.1


async def test_the_wait_for_a_post_change_frame_is_bounded() -> None:
    client = StubClient(captured_at_us=800)
    stop = asyncio.Event()

    async def frames() -> None:  # only frames captured before the change keep coming
        n = 2
        while not stop.is_set():
            await asyncio.sleep(SETTLE_S / 2)
            client.frames.add(frame(f"f{n}", f"h{n}").model_copy(update={"captured_at_us": 850}))
            n += 1

    feeder = asyncio.create_task(frames())
    took = await settle(client, (command("c1", CommandType.CLICK), done("c1", 900)))
    stop.set()
    await feeder
    assert 3 * SETTLE_S * 0.9 <= took < 3 * SETTLE_S + 0.2


async def test_waits_after_a_command_that_did_not_succeed() -> None:
    client = StubClient(captured_at_us=10_000)
    took = await settle(client, (command("c1", CommandType.INSPECT), done("c1", None, ok=False)))
    assert took >= SETTLE_S * 0.9


def test_prompt_finishing_rule_follows_independent_checks(tmp_path: Any) -> None:
    from anydive.config import ModelRef, load_config
    from anydive.planner.select import make_planner
    from anydive.planner.tools import FINISH_AFTER_INSPECT, FINISH_WHEN_CHECKED, system_prompt

    assert FINISH_AFTER_INSPECT in system_prompt("browser")
    assert FINISH_WHEN_CHECKED in system_prompt("browser", checked=True)
    assert "{" not in system_prompt("macos", checked=True)
    cfg = load_config({"ANTHROPIC_API_KEY": "sk-a", "ANYDIVE_HOME": str(tmp_path)})
    ref = ModelRef.parse("anthropic:claude-sonnet-5-5")
    planner = make_planner(ref, ScriptedProvider(), cfg, target="browser", checked=True)
    assert FINISH_WHEN_CHECKED in planner._system


async def _waits(*calls: tuple[str, str, dict[str, Any]]) -> list[tuple[str, Any]]:
    planner = ClaudePlanner(ScriptedProvider(turn(*calls)), "m")
    out = []
    async for p in planner.plan(Observation(frames=[frame()]), TaskState("r", "x", 0, 0)):
        if p.command.state is CommandState.READY:
            out.append((str(p.command.type), (p.command.args or {}).get("ms")))
    return out


async def test_trailing_wait_after_an_action_runs_with_zero_ms() -> None:
    click = ("c1", "left_click", {"coordinate": [5, 5]})
    wait = ("w1", "wait", {"duration": 1})
    assert await _waits(click, wait) == [("click", None), ("wait", 0)]
    assert await _waits(wait) == [("wait", 1000)]  # alone: the model wants the page to load
    typed = ("t1", "type", {"text": "a"})
    assert await _waits(click, wait, typed) == [("click", None), ("wait", 1000), ("text", None)]
    shot: tuple[str, str, dict[str, Any]] = ("s1", "screenshot", {})
    assert await _waits(click, wait, shot) == [("click", None), ("wait", 0)]
