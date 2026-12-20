"""Live smoke tests for the OpenRouter provider and the Decisions API. Never run in CI."""

from __future__ import annotations

import pytest

from anydive.config import load_config
from anydive.interfaces import ModelEventKind, ModelRequest
from anydive.providers import load_registry, make_decisions, make_provider
from anydive.providers.decisions import Question

pytestmark = pytest.mark.live


async def test_openrouter_streams_a_tool_call() -> None:
    cfg = load_config()
    provider = make_provider("openrouter:qwen/qwen4-35b-a3b", cfg, load_registry(cfg.home))
    request = ModelRequest(
        role="planner",
        model="qwen/qwen4-35b-a3b",
        system="Use the tools.",
        messages=[{"role": "user", "content": "Type the word hello with the type tool."}],
        tools=[
            {
                "name": "type",
                "description": "Type text.",
                "input_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            }
        ],
        max_tokens=200,
    )
    events = [e async for e in await provider.stream(request)]
    calls = [e for e in events if e.kind is ModelEventKind.TOOL_CALL]
    assert calls and calls[0].tool_name == "type"
    assert events[-1].kind is ModelEventKind.DONE


async def test_decisions_answers_a_text_question() -> None:
    client = make_decisions(load_config())
    result = await client.decide(
        "typesafe/jev-1.16",
        ["The page says: Order confirmed. Reference ORD-1."],
        {"ok": Question("noul", "Was the order confirmed?")},
    )
    assert result.answers["ok"].noul is not None and result.answers["ok"].noul > 0.5
