"""MCP server protocol (A-10.4): in-process dispatch and a stdio client harness that talks to
``python -m anydive.cli mcp serve`` the way an MCP client does."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from anydive.config import load_config
from anydive.mcp.server import PROTOCOL_VERSIONS, McpServer
from anydive.mcp.tools import Progress, ToolError, Tools
from anydive.proto import TraceEvent, TraceKind
from anydive.trace import SqliteTraceSink


class FakeTools(Tools):
    def __init__(self) -> None:
        super().__init__(load_config(env={"ANYDIVE_HOME": "/nonexistent"}))
        self.gate = asyncio.Event()

    async def call(
        self, name: str, args: Mapping[str, Any], progress: Progress | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if name == "slow":
            if progress is not None:
                await progress("step 1: Clicking")
            await self.gate.wait()
            return {"done": True}, []
        if name == "broken":
            raise ToolError("the executor is busy")
        if name == "crash":
            raise RuntimeError("bug")
        return await super().call(name, args, progress)


async def harness(tools: Tools) -> tuple[McpServer, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    async def write(message: dict[str, Any]) -> None:
        sent.append(message)

    return McpServer(tools, write), sent


async def settle(server: McpServer) -> None:
    for _ in range(20):
        await asyncio.sleep(0)
    await server.drain()


async def test_initialize_negotiates_version_and_lists_six_tools() -> None:
    server, sent = await harness(FakeTools())
    await server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
        }
    )
    await server.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }
    )
    await server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    await server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    await server.handle({"jsonrpc": "2.0", "id": 4, "method": "ping"})
    await server.handle({"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
    await settle(server)
    by_id = {m["id"]: m for m in sent}
    assert by_id[1]["result"]["protocolVersion"] == "2025-06-18"
    assert by_id[2]["result"]["protocolVersion"] == PROTOCOL_VERSIONS[0]
    assert by_id[1]["result"]["serverInfo"]["name"] == "anydive"
    tools = by_id[3]["result"]["tools"]
    assert [t["name"] for t in tools] == [
        "run_task",
        "observe",
        "act",
        "assert_state",
        "stop_run",
        "get_trace",
    ]
    for tool in tools:
        assert tool["description"] and tool["inputSchema"]["type"] == "object"
    assert by_id[4]["result"] == {}
    assert by_id[5]["error"]["code"] == -32601
    assert len(sent) == 5  # the notification got no response


async def test_progress_cancellation_and_errors() -> None:
    tools = FakeTools()
    server, sent = await harness(tools)
    await server.handle(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "slow", "arguments": {}, "_meta": {"progressToken": "p"}},
        }
    )
    await server.handle(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "slow", "arguments": {}},
        }
    )
    for _ in range(20):
        await asyncio.sleep(0)
    progress = [m for m in sent if m.get("method") == "notifications/progress"]
    assert progress == [
        {
            "jsonrpc": "2.0",
            "method": "notifications/progress",
            "params": {"progressToken": "p", "progress": 1, "message": "step 1: Clicking"},
        }
    ]
    await server.handle(
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 8}}
    )
    tools.gate.set()
    for name, mid in (("broken", 9), ("crash", 10), ("nope", 11)):
        await server.handle(
            {
                "jsonrpc": "2.0",
                "id": mid,
                "method": "tools/call",
                "params": {"name": name, "arguments": {}},
            }
        )
    await settle(server)
    by_id = {m["id"]: m for m in sent if "id" in m}
    assert by_id[7]["result"]["structuredContent"] == {"done": True}
    assert 8 not in by_id  # cancelled: no response
    assert by_id[9]["result"] == {
        "content": [{"type": "text", "text": "the executor is busy"}],
        "isError": True,
    }
    assert by_id[10]["error"]["code"] == -32603 and "bug" not in by_id[10]["error"]["message"]
    assert by_id[11]["error"]["code"] == -32602


async def _send(proc: asyncio.subprocess.Process, message: dict[str, Any]) -> None:
    assert proc.stdin is not None
    proc.stdin.write((json.dumps(message) + "\n").encode())
    await proc.stdin.drain()


async def _recv(proc: asyncio.subprocess.Process) -> dict[str, Any]:
    assert proc.stdout is not None
    line = await asyncio.wait_for(proc.stdout.readline(), 20)
    data: dict[str, Any] = json.loads(line)
    return data


async def test_stdio_client_harness(tmp_path: Path) -> None:
    sink = SqliteTraceSink.for_run(tmp_path / "runs", "r1")
    await sink.write(
        TraceEvent(
            run_id="r1",
            kind=TraceKind.RUN,
            row={
                "run_id": "r1",
                "started_at": "2026-12-20T10:00:00+00:00",
                "target": "browser",
                "policy_hash": "p",
                "config_hash": "c",
                "outcome": "success",
                "version": "0.0.0-test",
            },
        )
    )
    await sink.write(
        TraceEvent(
            run_id="r1",
            kind=TraceKind.COMMAND,
            row={
                "id": "c1",
                "batch": "b",
                "revision": 1,
                "type": "text",
                "args_json": json.dumps({"text": "my secret note"}),
            },
        )
    )
    await sink.aclose()
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env["ANYDIVE_HOME"] = str(tmp_path)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "anydive.cli",
        "mcp",
        "serve",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        await _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            },
        )
        init = await _recv(proc)
        assert init["result"]["capabilities"] == {"tools": {"listChanged": False}}
        await _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        await _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert len((await _recv(proc))["result"]["tools"]) == 6
        await _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_trace", "arguments": {"run_id": "last"}},
            },
        )
        result = (await _recv(proc))["result"]
        trace = result["structuredContent"]
        assert trace["run_id"] == "r1" and trace["redacted"] and trace["rows"] == 2
        assert "my secret note" not in json.dumps(result)
        assert json.loads(result["content"][0]["text"]) == trace
        await _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "get_trace", "arguments": {"run_id": "nope"}},
            },
        )
        assert (await _recv(proc))["result"]["isError"] is True
        await _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "run_task", "arguments": {}},
            },
        )
        assert "instruction is required" in (await _recv(proc))["result"]["content"][0]["text"]
        proc.stdin.write(b"not json\n")  # type: ignore[union-attr]
        assert (await _recv(proc))["error"]["code"] == -32700
    finally:
        assert proc.stdin is not None
        proc.stdin.close()
        await asyncio.wait_for(proc.wait(), 10)
    assert proc.returncode == 0


@pytest.mark.parametrize("name", ["stop_run", "get_trace"])
async def test_tools_need_a_run_id(name: str, tmp_path: Path) -> None:
    tools = Tools(load_config(env={"ANYDIVE_HOME": str(tmp_path)}))
    with pytest.raises(ToolError):
        await tools.call(name, {"run_id": "missing"}, None)
