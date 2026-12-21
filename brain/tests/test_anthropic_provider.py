"""Tests for the Anthropic provider (A-5.2), replaying recorded responses without network."""

from __future__ import annotations

from typing import Any

import httpx2
from a5_fixtures import load, replay_client
from anthropic import AsyncAnthropic

from anydive.config import Secret
from anydive.interfaces import ModelEvent, ModelEventKind, ModelRequest
from anydive.planner.anthropic import (
    AnthropicProvider,
    AnthropicTurnEnd,
    estimate_cost_usd,
    thinking_type,
)

REQUEST = ModelRequest(
    role="planner",
    model="claude-sonnet-5-5",
    system="system prompt",
    messages=[{"role": "user", "content": "go"}],
    tools=[{"type": "computer_toolset_20260801"}],
)


async def collect(provider: AnthropicProvider, request: ModelRequest) -> list[ModelEvent]:
    return [event async for event in await provider.stream(request)]


async def test_streams_each_tool_call_complete_and_in_order() -> None:
    provider = AnthropicProvider(client=replay_client(load("provider_batch.sse")))
    events = await collect(provider, REQUEST)
    kinds = [e.kind for e in events]
    assert kinds[-2:] == [ModelEventKind.USAGE, ModelEventKind.DONE]
    calls = [e for e in events if e.kind is ModelEventKind.TOOL_CALL]
    assert [c.tool_name for c in calls] == ["left_click", "type", "key"]
    assert calls[0].tool_input == {"coordinate": [640, 400]}
    assert calls[2].tool_input == {"text": "Return"}
    starts = [i for i, e in enumerate(events) if e.kind is ModelEventKind.TOOL_CALL_START]
    ends = [i for i, e in enumerate(events) if e.kind is ModelEventKind.TOOL_CALL]
    assert all(s < e for s, e in zip(starts, ends, strict=True))


async def test_done_carries_replayable_content_usage_and_timing() -> None:
    provider = AnthropicProvider(client=replay_client(load("provider_batch.sse")))
    done = (await collect(provider, REQUEST))[-1]
    assert isinstance(done, AnthropicTurnEnd)
    assert done.stop_reason == "tool_use"
    tool_blocks = [b for b in done.content if b["type"] == "tool_use"]
    assert len(tool_blocks) == 3
    assert all(b["toolset_name"] == "computer" for b in tool_blocks)
    assert done.input_tokens > 0 and done.output_tokens > 0
    assert done.cached_tokens > 0
    assert done.cost_usd is not None and done.cost_usd > 0
    assert done.timing is not None
    assert done.timing.first_tool_call_ns is not None and done.timing.finished_ns is not None
    assert done.timing.started_ns <= done.timing.first_tool_call_ns <= done.timing.finished_ns


async def test_api_error_becomes_one_error_event() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        body = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
        return httpx2.Response(529, json=body)

    client = AsyncAnthropic(
        api_key="test-key",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    events = await collect(AnthropicProvider(client=client), REQUEST)
    assert [e.kind for e in events] == [ModelEventKind.ERROR]
    assert events[0].error is not None and "529" in events[0].error
    assert "test-key" not in events[0].error


def test_params_cache_system_and_conversation_and_set_effort() -> None:
    provider = AnthropicProvider(client=replay_client(), effort="low")
    params = provider.build_params(REQUEST)
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert params["cache_control"] == {"type": "ephemeral"}
    assert params["output_config"] == {"effort": "low"}
    assert params["thinking"] == {"type": "adaptive"}
    override = ModelRequest(
        role="planner",
        model="m",
        system="s",
        messages=[],
        metadata={"effort": "high", "thinking": "between_tools"},
    )
    params = provider.build_params(override)
    assert params["output_config"] == {"effort": "high"}
    assert params["thinking"] == {"type": "between_tools"}


def test_needs_a_key_without_a_client() -> None:
    try:
        AnthropicProvider(api_key=None)
    except ValueError as exc:
        assert "ANTHROPIC_API_KEY" in str(exc)
    else:
        raise AssertionError("expected ValueError")
    assert AnthropicProvider(api_key=Secret("k")) is not None


def test_cost_estimate() -> None:
    assert estimate_cost_usd("claude-sonnet-5-5", 1_000_000, 0, 0, 0) == 2.0
    assert estimate_cost_usd("unknown-model", 1, 1, 1, 1) is None


def _use(cid: str, name: str, toolset: str | None) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_use", "id": cid, "name": name, "input": {}}
    if toolset:
        block["toolset_name"] = toolset
    return block


def _res(cid: str, toolset: str | None = None) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": cid, "content": "OK"}
    if toolset:
        block["toolset_name"] = toolset
    return block


def test_every_tool_result_echoes_its_tool_uses_toolset() -> None:
    # The A-0 headed run: messages[4].content[3] answered a draw_path tool_use the API returned
    # as a member of "computer", and the result carried no toolset_name (400).
    turn = [
        _use("u1", "key", "computer"),
        _use("u2", "key", "computer"),
        _use("u3", "left_click", "computer"),
        _use("u4", "draw_path", "computer"),
    ]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"type": "text", "text": "Task: draw"}]},
        {
            "role": "assistant",
            "content": [_use("a1", "key", "computer"), _use("a2", "inspect", None)],
        },
        {"role": "user", "content": [_res("a1", "computer"), _res("a2", "computer")]},
        {"role": "assistant", "content": turn},
        {
            "role": "user",
            "content": [
                _res("u1", "computer"),
                _res("u2", "computer"),
                _res("u3", "computer"),
                _res("u4"),
                {"type": "text", "text": "Current screen:"},
            ],
        },
    ]
    request = ModelRequest(role="planner", model="m", system="s", messages=messages)
    sent = AnthropicProvider(client=replay_client()).build_params(request)["messages"]
    assert sent[4]["content"][3] == _res("u4", "computer")
    assert sent[4]["content"][4] == {"type": "text", "text": "Current screen:"}
    assert sent[2]["content"][1] == _res("a2")  # a plain tool's result carries none
    assert sent[4]["content"][0] is messages[4]["content"][0]  # right ones are left alone
    assert "toolset_name" not in messages[4]["content"][3]  # the caller's list is not mutated


def test_thinking_off_maps_to_what_each_model_accepts() -> None:
    # Haiku takes "disabled"; Sonnet and Opus reject it and take "between_tools" (API 400s seen
    # on 2026-12-21). Any spelling of "off" becomes the one the model accepts.
    for off in ("off", "disabled", "between_tools"):
        assert thinking_type("claude-haiku-5-5", off) == "disabled"
        assert thinking_type("claude-sonnet-5-5", off) == "between_tools"
        assert thinking_type("claude-opus-5-5", off) == "between_tools"
    assert thinking_type("claude-sonnet-5-5", "adaptive") == "adaptive"
    provider = AnthropicProvider(client=replay_client())
    request = ModelRequest(
        role="gate",
        model="claude-sonnet-5-5",
        system="s",
        messages=[],
        metadata={"thinking": "off"},
    )
    assert provider.build_params(request)["thinking"] == {"type": "between_tools"}
