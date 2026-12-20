"""OpenRouter provider (A-6.1): translation, streaming, cost, typed errors and retry.

Replays a recorded OpenRouter stream (``fixtures/a6/openrouter_batch.sse``) and hand-built ones
through ``httpx2.MockTransport``. No network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest

from anydive.config import Secret
from anydive.interfaces import ModelEvent, ModelEventKind, ModelRequest
from anydive.planner.anthropic import AnthropicTurnEnd
from anydive.providers import OpenRouterProvider, RetryPolicy, load_registry
from anydive.providers.openrouter import INVALID_ARGS, to_chat_messages, to_chat_tools

FIXTURES = Path(__file__).parent / "fixtures" / "a6"
KEY = Secret("test-key")
TOOLS = [
    {"name": "left_click", "description": "click", "input_schema": {"type": "object"}},
    {"name": "type", "description": "type", "input_schema": {"type": "object"}},
]
REQUEST = ModelRequest(
    role="planner",
    model="qwen/qwen4-35b-a3b",
    system="sys",
    messages=[{"role": "user", "content": [{"type": "text", "text": "go"}]}],
    tools=TOOLS,
)
NO_WAIT = RetryPolicy(attempts=3, base_s=0.0, max_s=0.0)


def sse(*chunks: dict[str, Any]) -> bytes:
    lines = [": OPENROUTER PROCESSING", ""]
    lines += [f"data: {json.dumps(c)}\n" for c in chunks]
    return ("\n".join(lines) + "\ndata: [DONE]\n\n").encode()


def provider(handler: Callable[[httpx2.Request], httpx2.Response], **kw: Any) -> OpenRouterProvider:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return OpenRouterProvider(KEY, client=client, registry=load_registry(), retry=NO_WAIT, **kw)


async def collect(p: OpenRouterProvider, req: ModelRequest = REQUEST) -> list[ModelEvent]:
    return [e async for e in await p.stream(req)]


def fixture_handler(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, content=(FIXTURES / "openrouter_batch.sse").read_bytes())


async def test_recorded_stream_yields_two_complete_calls_then_usage_and_done() -> None:
    events = await collect(provider(fixture_handler))
    kinds = [e.kind for e in events]
    assert kinds[-2:] == [ModelEventKind.USAGE, ModelEventKind.DONE]
    calls = [e for e in events if e.kind is ModelEventKind.TOOL_CALL]
    # recorded as the model sent them (it put type first)
    assert [c.tool_name for c in calls] == ["type", "left_click"]
    assert calls[0].tool_input == {"text": "Ana Lima"}
    assert calls[1].tool_input == {"coordinate": [320, 110]}
    # the first call is complete as soon as the second starts, before the stream ends
    first_done = kinds.index(ModelEventKind.TOOL_CALL)
    second_start = [i for i, k in enumerate(kinds) if k is ModelEventKind.TOOL_CALL_START][1]
    assert first_done < second_start
    done = events[-1]
    assert isinstance(done, AnthropicTurnEnd)
    assert done.stop_reason == "tool_use"
    assert [b["name"] for b in done.content if b["type"] == "tool_use"] == ["type", "left_click"]
    assert done.cost_usd is not None and done.cost_usd > 0
    assert done.input_tokens > 0 and done.output_tokens > 0
    assert done.timing is not None and done.timing.first_tool_call_ns is not None


async def test_body_carries_routing_prefs_reasoning_usage_and_parallel_calls() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-key"
        return fixture_handler(request)

    await collect(provider(handler))
    body = seen[0]
    assert body["provider"] == {"sort": "latency"}
    assert body["reasoning"] == {"enabled": False}
    assert body["usage"] == {"include": True}
    assert body["parallel_tool_calls"] is True
    assert body["stream"] is True
    assert body["tools"][0]["function"]["name"] == "left_click"


async def test_cost_falls_back_to_registry_prices_without_usage_cost() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            content=sse(
                {"choices": [{"delta": {"content": "hi"}}]},
                {
                    "choices": [{"delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0},
                },
            ),
        )

    done = (await collect(provider(handler)))[-1]
    assert isinstance(done, AnthropicTurnEnd)
    assert done.stop_reason == "end_turn"
    assert done.cost_usd == pytest.approx(0.02)  # qwen4-35b-a3b input price per M
    assert done.content == ({"type": "text", "text": "hi"},)


async def test_retries_429_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx2.Response(429, json={"error": {"message": "slow down"}})
        return fixture_handler(request)

    events = await collect(provider(handler))
    assert calls["n"] == 2
    assert events[-1].kind is ModelEventKind.DONE


async def test_auth_error_is_typed_not_retried_and_keyless() -> None:
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        return httpx2.Response(401, json={"error": {"message": "No auth credentials found"}})

    events = await collect(provider(handler))
    assert calls["n"] == 1
    assert [e.kind for e in events] == [ModelEventKind.ERROR]
    assert events[0].error is not None and events[0].error.startswith("AuthError(401)")
    assert "test-key" not in events[0].error


async def test_server_errors_exhaust_retries() -> None:
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        return httpx2.Response(502, text="bad gateway")

    events = await collect(provider(handler))
    assert calls["n"] == 3
    assert events[-1].kind is ModelEventKind.ERROR
    assert "ServerError(502)" in (events[-1].error or "")


async def test_connection_error_is_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx2.ConnectError("refused")
        return fixture_handler(request)

    events = await collect(provider(handler))
    assert events[-1].kind is ModelEventKind.DONE


async def test_error_inside_the_stream_becomes_one_error_event() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            content=sse(
                {"choices": [{"delta": {"content": "x"}}]},
                {"error": {"code": 502, "message": "upstream died"}},
            ),
        )

    events = await collect(provider(handler))
    assert events[0].kind is ModelEventKind.TEXT
    assert events[-1].kind is ModelEventKind.ERROR
    assert "StreamError" in (events[-1].error or "")


async def test_invalid_arguments_are_flagged_and_same_index_new_id_is_a_new_call() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        part = {"index": 0, "type": "function"}
        return httpx2.Response(
            200,
            content=sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    part
                                    | {"id": "a", "function": {"name": "type", "arguments": '{"te'}}
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    part
                                    | {
                                        "id": "b",
                                        "function": {"name": "type", "arguments": '{"text":"ok"}'},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ),
        )

    events = await collect(provider(handler))
    calls = [e for e in events if e.kind is ModelEventKind.TOOL_CALL]
    assert [c.call_id for c in calls] == ["a", "b"]
    assert calls[0].tool_input is not None and INVALID_ARGS in calls[0].tool_input
    assert calls[1].tool_input == {"text": "ok"}


def test_neutral_messages_translate_to_chat_messages() -> None:
    image = {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"},
    }
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "Task: x"}, image]},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "ok"},
                {
                    "type": "tool_use",
                    "id": "c1",
                    "name": "left_click",
                    "input": {"coordinate": [1, 2]},
                },
                {"type": "tool_use", "id": "c2", "name": "zoom", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "c1",
                    "content": "OK",
                    "toolset_name": "computer",
                },
                {"type": "tool_result", "tool_use_id": "c2", "content": [image], "is_error": False},
                {"type": "text", "text": "Current screen:"},
                image,
            ],
        },
    ]
    out = to_chat_messages("sys", messages)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "tool", "user"]
    assert out[1]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64,QUJD"},
    }
    assert out[2]["tool_calls"][0]["function"] == {
        "name": "left_click",
        "arguments": '{"coordinate":[1,2]}',
    }
    assert out[3] == {"role": "tool", "tool_call_id": "c1", "content": "OK"}
    assert "next message" in out[4]["content"]
    last = out[5]["content"]
    assert last[0]["text"].startswith("Image from tool call c2")
    assert sum(1 for p in last if p["type"] == "image_url") == 2


def test_error_results_are_marked_and_toolsets_are_refused() -> None:
    out = to_chat_messages(
        "",
        [
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "c", "content": "bad", "is_error": True}
                ],
            }
        ],
    )
    assert out == [{"role": "tool", "tool_call_id": "c", "content": "ERROR: bad"}]
    with pytest.raises(ValueError, match="Anthropic"):
        to_chat_tools([{"type": "computer_toolset_20260801"}])


def test_openai_dialect_uses_its_own_usage_and_token_fields() -> None:
    p = OpenRouterProvider(KEY, registry=load_registry(), base_url="https://api.openai.com/v1")
    body = p.build_body(ModelRequest("planner", "gpt-5.5", "s", [], max_tokens=10))
    assert body["max_completion_tokens"] == 10
    assert "usage" not in body and "provider" not in body
    assert body["stream_options"] == {"include_usage": True}


def test_key_is_required() -> None:
    with pytest.raises(ValueError, match="API key"):
        OpenRouterProvider(None)
