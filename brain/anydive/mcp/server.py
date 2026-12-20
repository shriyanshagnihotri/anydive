"""MCP server on stdio (A-10.4, C-10): newline-delimited JSON-RPC 2.0.

Implements the parts of the Model Context Protocol a tool server needs: ``initialize``,
``ping``, ``tools/list``, ``tools/call``, progress notifications for calls that carry a
``progressToken``, and ``notifications/cancelled``. Requests run concurrently, so ``stop_run``
works while ``run_task`` is still running. stdout carries protocol messages only; diagnostics go
to stderr. No dependency beyond the standard library.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from typing import Any, Final

from anydive import __version__
from anydive.config import Config
from anydive.mcp.tools import Progress, ToolError, Tools

__all__ = ["PROTOCOL_VERSIONS", "McpServer", "serve_stdio"]

log = logging.getLogger(__name__)

#: MCP revisions this server speaks, newest first.
PROTOCOL_VERSIONS: Final = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_MAX_LINE: Final = 4 * 1024 * 1024

INSTRUCTIONS: Final = (
    "AnyDive operates a browser or macOS app from a plain instruction. Prefer run_task for a "
    "whole task; it returns a short outcome and the run_id. Read details with get_trace. Use "
    "observe, act and assert_state for single steps. Approvals are not available through MCP: "
    "any action the policy marks 'ask' is denied."
)

Writer = Callable[[dict[str, Any]], Awaitable[None]]


class McpServer:
    """Dispatches JSON-RPC messages to :class:`Tools`."""

    def __init__(self, tools: Tools, write: Writer) -> None:
        self._tools = tools
        self._write = write
        self._inflight: dict[Any, asyncio.Task[None]] = {}

    async def handle(self, message: dict[str, Any]) -> None:
        """Handle one decoded message. Requests get a response; notifications do not."""
        method = message.get("method")
        msg_id = message.get("id")
        if not isinstance(method, str):
            if msg_id is not None and "result" not in message and "error" not in message:
                await self._error(msg_id, -32600, "invalid request")
            return  # responses to our own requests: none are sent
        if msg_id is None:
            await self._notification(method, message.get("params") or {})
            return
        task = asyncio.create_task(self._request(msg_id, method, message.get("params") or {}))
        self._inflight[msg_id] = task
        task.add_done_callback(lambda _t: self._inflight.pop(msg_id, None))

    async def drain(self) -> None:
        """Wait for in-flight requests (on end of input)."""
        if self._inflight:
            await asyncio.gather(*self._inflight.values(), return_exceptions=True)

    async def _notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "notifications/cancelled":
            task = self._inflight.get(params.get("requestId"))
            if task is not None:
                task.cancel()

    async def _request(self, msg_id: Any, method: str, params: dict[str, Any]) -> None:
        try:
            if method == "initialize":
                result: dict[str, Any] = self._initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._tools.specs()}
            elif method == "tools/call":
                result = await self._call(params)
            else:
                await self._error(msg_id, -32601, f"method not found: {method}")
                return
        except asyncio.CancelledError:
            return  # cancelled by the client: no response (MCP)
        except ToolError as exc:
            await self._error(msg_id, -32602, str(exc))
            return
        except Exception as exc:
            log.exception("request %s failed", method)
            await self._error(msg_id, -32603, f"internal error: {type(exc).__name__}")
            return
        await self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "anydive", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    async def _call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ToolError("tools/call needs a name and an arguments object")
        token = (params.get("_meta") or {}).get("progressToken")
        progress = self._progress(token) if token is not None else None
        try:
            payload, extra = await self._tools.call(name, args, progress)
        except ToolError as exc:
            if str(exc).startswith("unknown tool"):
                raise
            # Tool failures are results the model can read, not protocol errors (MCP).
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        text = json.dumps(payload, separators=(",", ":"), default=str)
        return {
            "content": [{"type": "text", "text": text}, *extra],
            "structuredContent": payload,
            "isError": False,
        }

    def _progress(self, token: Any) -> Progress:
        count = 0

        async def report(message: str, total: float | None = None) -> None:
            nonlocal count
            count += 1
            params: dict[str, Any] = {"progressToken": token, "progress": count, "message": message}
            if total is not None:
                params["total"] = total
            await self._write(
                {"jsonrpc": "2.0", "method": "notifications/progress", "params": params}
            )

        return report

    async def _error(self, msg_id: Any, code: int, message: str) -> None:
        await self._write(
            {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
        )


async def serve_stdio(cfg: Config, *, default_target: str = "browser") -> None:
    """Serve on this process's stdin and stdout until stdin closes."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=_MAX_LINE)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    lock = asyncio.Lock()
    out = sys.stdout.buffer

    async def write(message: dict[str, Any]) -> None:
        data = (json.dumps(message, separators=(",", ":"), default=str) + "\n").encode()
        async with lock:
            out.write(data)
            out.flush()

    tools = Tools(cfg, default_target=default_target)
    server = McpServer(tools, write)
    await serve(reader, server)
    await tools.aclose()


async def serve(reader: asyncio.StreamReader, server: McpServer) -> None:
    """Read messages until end of input, then finish in-flight requests."""
    while True:
        try:
            line = await reader.readline()
        except ValueError:  # a line over the limit
            continue
        if not line:
            break
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            with contextlib.suppress(Exception):
                await server._error(None, -32700, "parse error")
            continue
        if isinstance(message, dict):
            await server.handle(message)
    await server.drain()
