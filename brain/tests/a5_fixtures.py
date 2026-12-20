"""Recorded Anthropic responses for A-5 tests, and the helpers that record and replay them.

A fixture is the raw server-sent-events body of one Messages API response, nothing else: no
request, no headers, no key (D-12). Tests replay it through the real ``anthropic`` SDK with an
``httpx2.MockTransport``, so no test touches the network.

Recording (live, costs a few cents; keys loaded only in a subshell):

    ( set -a; . ~/.anydive/env; set +a; cd brain && \
      uv run python tests/a5_fixtures.py record-provider )
"""

from __future__ import annotations

import asyncio
import base64
import os
import struct
import sys
import zlib
from collections.abc import Sequence
from pathlib import Path

import httpx2
from anthropic import AsyncAnthropic

FIXTURES = Path(__file__).parent / "fixtures" / "a5"


def solid_png(width: int, height: int, rgb: tuple[int, int, int] = (240, 240, 240)) -> str:
    """A synthetic solid-colour PNG as base64, with a dark bar across the top (R-8: no real
    screen content in fixtures or tests)."""
    bar = bytes((40, 40, 40)) * width
    body = bytes(rgb) * width
    rows = b"".join(b"\x00" + (bar if y < height // 20 else body) for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode()


def replay_client(*bodies: bytes) -> AsyncAnthropic:
    """An SDK client whose successive calls return the given SSE bodies."""
    queue = list(bodies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if not queue:
            return httpx2.Response(500, json={"type": "error", "error": {"message": "no fixture"}})
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=queue.pop(0)
        )

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return AsyncAnthropic(api_key="test-key", http_client=http, max_retries=0)


def load(name: str) -> bytes:
    """Read one recorded SSE body."""
    return (FIXTURES / name).read_bytes()


class _Tee(httpx2.AsyncBaseTransport):
    """Passes requests through and keeps each response body."""

    def __init__(self) -> None:
        self._inner = httpx2.AsyncHTTPTransport()
        self.bodies: list[bytes] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        body = await response.aread()
        self.bodies.append(body)
        headers = {
            k: v
            for k, v in response.headers.items()
            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
        }
        return httpx2.Response(response.status_code, headers=headers, content=body)


def recording_client() -> tuple[AsyncAnthropic, _Tee]:
    """A live SDK client that also records every response body."""
    tee = _Tee()
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is not set")
    client = AsyncAnthropic(api_key=key, http_client=httpx2.AsyncClient(transport=tee))
    return client, tee


async def _record_provider() -> None:
    from anydive.interfaces import ModelRequest
    from anydive.planner.anthropic import AnthropicProvider

    client, tee = recording_client()
    provider = AnthropicProvider(client=client)
    request = ModelRequest(
        role="planner",
        model="claude-sonnet-5-5",
        system="You operate a computer for the user. Act with the computer tools.",
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": solid_png(1280, 800),
                        },
                    },
                    {
                        "type": "text",
                        "text": "In one turn: click at (640, 400), type 'hello', press Return. "
                        "Do not take a screenshot first.",
                    },
                ],
            }
        ],
        tools=[{"type": "computer_toolset_20260801", "configs": {"zoom": {"enabled": False}}}],
        max_tokens=2048,
    )
    async for event in await provider.stream(request):
        print(event.kind, event.tool_name or "", event.tool_input or "", event.error or "")
    out = FIXTURES / "provider_batch.sse"
    out.write_bytes(tee.bodies[-1])
    print("wrote", out)


def main(argv: Sequence[str]) -> None:
    if argv[:1] == ["record-provider"]:
        asyncio.run(_record_provider())
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
