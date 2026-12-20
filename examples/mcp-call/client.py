"""Call AnyDive from another program over MCP (stdio, JSON-RPC 2.0), with the standard library.

This is what an agent host does when it uses AnyDive as a tool: start `anydive mcp serve`,
initialise, list the tools, call `run_task`, then read the redacted trace with `get_trace`.

    python3 examples/mcp-call/client.py [--env-file ~/.anydive/env] [--base-url URL]

Needs a running browser executor (`anydive executor start --target browser`) and the order form
served at --base-url (examples/web-form/run.sh shows how). MCP runs are unattended, so the run
uses examples/web-form/policy.yaml, which preapproves submitting that form on 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
POLICY = HERE.parent / "web-form" / "policy.yaml"


class McpClient:
    """A minimal MCP client over a child process's stdin and stdout."""

    def __init__(self, argv: list[str]) -> None:
        self._proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        self._ids = itertools.count(1)

    def _send(self, message: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(message) + "\n")
        self._proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a notification (no response)."""
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send a request and wait for its response; print progress notifications meanwhile."""
        msg_id = next(self._ids)
        self._send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            message = json.loads(line)
            if message.get("method") == "notifications/progress":
                print(f"  progress: {message['params'].get('message', '')}")
                continue
            if message.get("id") != msg_id:
                continue
            if "error" in message:
                raise RuntimeError(f"{method}: {message['error']['message']}")
            return message["result"]
        raise RuntimeError("the MCP server closed its output")

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """``tools/call``; returns the tool's structured result."""
        result = self.request(
            "tools/call",
            {"name": name, "arguments": arguments, "_meta": {"progressToken": name}},
        )
        if result.get("isError"):
            raise RuntimeError(f"{name}: {result['content'][0]['text']}")
        payload: dict[str, Any] = result["structuredContent"]
        return payload

    def close(self) -> None:
        """Close stdin, which ends the server."""
        assert self._proc.stdin is not None
        self._proc.stdin.close()
        self._proc.wait(timeout=10)


def main() -> int:
    """Run the example. Exit 0 when the task succeeded."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env-file", default=str(Path("~/.anydive/env").expanduser()))
    ap.add_argument("--base-url", default="http://127.0.0.1:8765")
    args = ap.parse_args()

    server = ["anydive", "--env-file", args.env_file, "mcp", "serve", "--target", "browser"]
    client = McpClient(server)
    try:
        init = client.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "anydive-example", "version": "0"},
            },
        )
        client.notify("notifications/initialized")
        print(f"server: {init['serverInfo']['name']} {init['serverInfo']['version']}")
        tools = client.request("tools/list")["tools"]
        print("tools:", ", ".join(t["name"] for t in tools))

        outcome = client.call_tool(
            "run_task",
            {
                "instruction": "Order 3 Pro seats for Ana Lima, email ana.lima@example.test. "
                "Accept the terms and submit the order.",
                "target": "browser",
                "start_url": f"{args.base_url}/form.html",
                "policy": str(POLICY),
                "budget": {"max_steps": 30, "max_minutes": 3, "max_cost_usd": 0.5},
                "assertions": [
                    {"kind": "text_visible", "text": "Order confirmed"},
                    {"kind": "url_is", "url": f"{args.base_url}/form.html#confirmed"},
                ],
            },
        )
        print("run_task:", json.dumps(outcome, indent=2))

        trace = client.call_tool("get_trace", {"run_id": outcome["run_id"]})
        print("get_trace summary:", json.dumps(trace.get("summary"), indent=2))
        return 0 if outcome.get("outcome") == "success" else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
