"""The six MCP tools (A-10.4) against the real executor's fake target and a scripted model."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a5_planner_helpers import ScriptedProvider, turn
from a8_executor import build_executor, real_executor

from anydive.config import load_config
from anydive.interfaces import (
    GateContext,
    GateDecision,
    GateVerdict,
    ModelEvent,
    ModelEventKind,
    ModelRequest,
    PlannedCommand,
)
from anydive.mcp import tools as tools_module
from anydive.mcp.tools import ToolError, Tools

TYPE = ("t1", "type", {"text": "Ana Lima"})
DONE = ("t2", "finish", {"outcome": "done", "reason": "typed the name"})
SCRIPT = {
    "readbacks": {
        "text": {"text": "Order confirmed\nReference ORD-9348"},
        "dom": {
            "nodes": [
                {
                    "role": "status",
                    "name": "Order confirmed",
                    "bounds": {"x": 1, "y": 2, "width": 30, "height": 40},
                    "attributes": {"id": "confirmation"},
                }
            ]
        },
    },
    "url": "http://127.0.0.1/form.html#confirmed",
}


@pytest.fixture(scope="module")
def executor_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_executor(tmp_path_factory.mktemp("a10-mcp"))


@pytest.fixture
async def url(executor_bin: Path, tmp_path: Path) -> AsyncIterator[str]:
    script = tmp_path / "fake.json"
    script.write_text(json.dumps(SCRIPT), encoding="utf-8")
    async with real_executor(
        executor_bin, "--target", "fake", "--fake-script", str(script)
    ) as found:
        yield found


def make_tools(tmp_path: Path, url: str, provider: Any = None) -> Tools:
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path), "ANYDIVE_EXECUTOR_URL": url})
    return Tools(cfg, default_target="browser", provider=provider)


async def test_run_task_reports_progress_and_get_trace_reads_it(url: str, tmp_path: Path) -> None:
    tools = make_tools(tmp_path, url, ScriptedProvider(turn(TYPE), turn(DONE)))
    notes: list[str] = []

    async def progress(message: str) -> None:
        notes.append(message)

    out, extra = await tools.call(
        "run_task",
        {
            "instruction": "Type the name",
            "assertions": [{"kind": "text_visible", "text": "Order confirmed"}],
            "budget": {"max_steps": 5, "max_minutes": 1},
        },
        progress,
    )
    assert extra == []
    assert out["outcome"] == "success" and out["verified"] is True
    assert out["summary"] == "typed the name" and out["failed_checks"] == []
    await asyncio.sleep(0)
    assert notes[0] == "step 1: Typing 8 characters"
    trace, _ = await tools.call("get_trace", {"run_id": out["run_id"]}, None)
    assert trace["status"] == "finished" and trace["summary"]["outcome"] == "success"
    assert "Ana Lima" not in trace["jsonl"]
    raw, _ = await tools.call(
        "get_trace",
        {"run_id": out["run_id"], "redacted": False, "kinds": ["command"], "max_rows": 1},
        None,
    )
    assert raw["rows"] == 1 and raw["truncated"] is True and "stop" in raw["jsonl"]
    again, _ = await tools.call("stop_run", {"run_id": out["run_id"]}, None)
    assert again["outcome"] == "success"


class Hang:
    """A provider that never answers, so the run stays busy until stopped."""

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        async def gen() -> AsyncIterator[ModelEvent]:
            await asyncio.Event().wait()
            yield ModelEvent(ModelEventKind.DONE)

        return gen()


async def test_run_without_wait_then_stop(url: str, tmp_path: Path) -> None:
    tools = make_tools(tmp_path, url, Hang())
    out, _ = await tools.call("run_task", {"instruction": "Wait", "wait": False}, None)
    assert out["status"] == "running"
    await asyncio.sleep(0.5)
    with pytest.raises(ToolError, match="busy"):
        await tools.call("observe", {}, None)
    running, _ = await tools.call("get_trace", {"run_id": out["run_id"]}, None)
    assert running["status"] == "running"
    stopped, _ = await tools.call("stop_run", {"run_id": out["run_id"]}, None)
    assert stopped["outcome"] == "aborted"
    trace, _ = await tools.call("get_trace", {"run_id": out["run_id"]}, None)
    assert trace["summary"]["outcome"] == "aborted"
    await tools.aclose()


async def test_observe_text_tree_and_image(url: str, tmp_path: Path) -> None:
    tools = make_tools(tmp_path, url)
    text, extra = await tools.call("observe", {}, None)
    assert text["readback"]["text"].startswith("Order confirmed")
    assert text["readback"]["url"].endswith("#confirmed")
    assert set(text["frame"]) == {"frame_id", "width", "height", "hash"}
    assert extra == []  # no raw frame by default
    tree, _ = await tools.call("observe", {"kind": "dom"}, None)
    assert tree["readback"]["tree"] == "status name='Order confirmed' @(1,2,30x40)"
    _, image = await tools.call("observe", {"kind": "frame", "include_image": True}, None)
    assert image[0]["type"] == "image" and image[0]["mimeType"] == "image/png"
    with pytest.raises(ToolError):
        await tools.call("observe", {"kind": "smell"}, None)


async def test_assert_state(url: str, tmp_path: Path) -> None:
    tools = make_tools(tmp_path, url)
    ok, _ = await tools.call(
        "assert_state", {"assertion": {"kind": "text_visible", "text": "order confirmed"}}, None
    )
    assert ok["verdict"] == "pass"
    bad, _ = await tools.call(
        "assert_state", {"assertion": {"kind": "url_is", "url": "http://elsewhere/"}}, None
    )
    assert bad["verdict"] == "fail"
    with pytest.raises(ToolError):
        await tools.call("assert_state", {"assertion": {"kind": "vibes"}}, None)


class DenyText:
    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        if str(cmd.command.type) == "text":
            return GateDecision(GateVerdict.ASK, "would type", "send_message")
        return GateDecision(GateVerdict.ALLOW, "fine")


async def test_act_runs_commands_through_the_gate(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = make_tools(tmp_path, url)
    out, _ = await tools.call(
        "act",
        {
            "commands": [
                {"type": "click", "args": {"x": 10, "y": 10, "button": "left", "count": 1}},
                {"type": "wait", "args": {"ms": 10}},
            ]
        },
        None,
    )
    assert [r["status"] for r in out["results"]] == ["succeeded", "succeeded"]
    monkeypatch.setattr(tools_module, "load_gate", lambda path, interactive: DenyText())
    denied, _ = await tools.call(
        "act",
        {
            "commands": [
                {"type": "click", "args": {"x": 10, "y": 10, "button": "left", "count": 1}},
                {"type": "text", "args": {"text": "hello"}},
                {"type": "wait", "args": {"ms": 10}},
            ]
        },
        None,
    )
    assert [r["status"] for r in denied["results"]] == ["succeeded", "denied"]
    for bad in ([], [{"type": "teleport", "args": {}}], [{"type": "click", "args": {}}]):
        with pytest.raises(ToolError):
            await tools.call("act", {"commands": bad}, None)


async def test_tools_without_an_executor(tmp_path: Path) -> None:
    from a5_mock_executor import free_port

    tools = make_tools(tmp_path, f"ws://127.0.0.1:{free_port()}/v0/session")
    with pytest.raises(ToolError, match="anydive executor start"):
        await tools.call("observe", {}, None)
