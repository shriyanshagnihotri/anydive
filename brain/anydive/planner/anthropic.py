"""Anthropic provider: the C-6 ``Provider`` default (A-5.2, D-4).

Streams one Messages API call with the official ``anthropic`` SDK and normalises it into
:class:`~anydive.interfaces.ModelEvent` values:

- ``TOOL_CALL_START`` when a ``tool_use`` block opens (name known, input not yet);
- ``TOOL_CALL`` when it closes with its complete input. Toolset member inputs arrive as one
  complete ``input_json_delta`` (Anthropic tool reference, "Client toolsets"), and user-defined
  tools are left buffered (no ``eager_input_streaming``), so every input is complete and
  validated by the API when it is emitted;
- ``TEXT`` for visible text deltas;
- ``USAGE`` once, with token counts; then
- :class:`AnthropicTurnEnd` (kind ``DONE``) carrying the assistant content blocks exactly as
  returned, so the planner can replay them (thinking blocks included, unchanged), plus the stop
  reason, timings and estimated cost.

API errors become one ``ERROR`` event. Cancelling the consumer closes the HTTP stream.

Prompt caching: one breakpoint on the system prompt (tools render before it, so tools and system
are one cached prefix) and top-level automatic caching, which marks the end of the conversation
so an append-only conversation reuses its prefix turn after turn.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

import anthropic
from anthropic import AsyncAnthropic

from anydive.config import Secret
from anydive.interfaces import ModelEvent, ModelEventKind, ModelRequest
from anydive.planner.results import pair_toolsets

__all__ = [
    "META_EFFORT",
    "META_THINKING",
    "PRICES_USD_PER_MTOK",
    "THINKING_OFF",
    "AnthropicProvider",
    "AnthropicTurnEnd",
    "CallTiming",
    "estimate_cost_usd",
    "thinking_type",
]

#: Metadata keys of :class:`ModelRequest` this provider reads.
META_EFFORT: Final = "effort"
META_THINKING: Final = "thinking"
#: Provider-neutral ``thinking`` value: no thinking before the answer. Models disagree on how to
#: say it: Haiku takes ``disabled``; Sonnet and Opus reject that and take ``between_tools``.
THINKING_OFF: Final = "off"
_OFF_VALUES: Final = frozenset({THINKING_OFF, "disabled", "between_tools"})

#: USD per million tokens: (input, output, cache read, cache write 5 min). Verified against
#: Anthropic's model table on 2026-12-20; used only for budgets and reports.
PRICES_USD_PER_MTOK: Final[Mapping[str, tuple[float, float, float, float]]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}


def estimate_cost_usd(
    model: str, input_tokens: int, cache_read: int, cache_write: int, output_tokens: int
) -> float | None:
    """Estimated cost of one call, or None for a model without a known price.

    ``input_tokens`` excludes cached reads and cache writes, as the API reports it.
    """
    price = PRICES_USD_PER_MTOK.get(model)
    if price is None:
        return None
    p_in, p_out, p_read, p_write = price
    total = (
        input_tokens * p_in + output_tokens * p_out + cache_read * p_read + cache_write * p_write
    )
    return round(total / 1_000_000, 6)


@dataclass(frozen=True, slots=True)
class CallTiming:
    """Monotonic nanosecond timestamps of one model call."""

    started_ns: int
    first_token_ns: int | None = None
    first_tool_call_ns: int | None = None
    finished_ns: int | None = None


@dataclass(frozen=True, slots=True)
class AnthropicTurnEnd(ModelEvent):
    """The ``DONE`` event of an Anthropic call: what the planner needs to continue."""

    content: tuple[Mapping[str, Any], ...] = ()
    stop_reason: str | None = None
    message_id: str | None = None
    timing: CallTiming | None = None
    cost_usd: float | None = None
    cache_write_tokens: int = 0


@dataclass(frozen=True, slots=True)
class _Usage:
    input_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class _CallState:
    timing: CallTiming
    usage: _Usage = field(default_factory=_Usage)


class AnthropicProvider:
    """C-6 ``Provider`` for Claude on Anthropic's API.

    ``api_key`` comes from :class:`anydive.config.Config` (C-9) and is revealed only when the SDK
    client is built. Pass ``client`` to inject a prepared ``AsyncAnthropic`` (tests use one with
    a mock transport). ``effort`` and ``thinking`` are defaults; a request may override them
    through its ``metadata`` keys ``effort`` and ``thinking`` (``adaptive``, or ``off`` for none).
    """

    def __init__(
        self,
        api_key: Secret | None = None,
        *,
        client: AsyncAnthropic | None = None,
        effort: str | None = "low",
        thinking: str = "adaptive",
        timeout_s: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        if client is None:
            if not api_key:
                raise ValueError("ANTHROPIC_API_KEY is not set (C-9)")
            client = AsyncAnthropic(
                api_key=api_key.reveal(), timeout=timeout_s, max_retries=max_retries
            )
        self._client = client
        self._effort = effort
        self._thinking = thinking

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        """Start one streaming call; iterate the returned iterator for its events."""
        return self._events(request)

    def build_params(self, request: ModelRequest) -> dict[str, Any]:
        """The keyword arguments for ``messages.stream`` (public for tests and recording)."""
        effort = request.metadata.get(META_EFFORT, self._effort)
        thinking = request.metadata.get(META_THINKING, self._thinking)
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [dict(m) for m in pair_toolsets(request.messages)],
            "tools": [dict(t) for t in request.tools],
            "cache_control": {"type": "ephemeral"},
            "thinking": {"type": thinking_type(request.model, thinking)},
        }
        if effort:
            params["output_config"] = {"effort": effort}
        return params

    async def _events(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        state = _CallState(CallTiming(started_ns=time.monotonic_ns()))
        params = self.build_params(request)
        try:
            async with self._client.messages.stream(**params) as stream:
                async for event in stream:
                    for out in _translate(event, state):
                        yield out
                message = await stream.get_final_message()
        except anthropic.APIError as exc:
            yield ModelEvent(ModelEventKind.ERROR, error=_describe_error(exc))
            return
        usage = message.usage
        state.usage = _Usage(
            input_tokens=usage.input_tokens or 0,
            cache_read=usage.cache_read_input_tokens or 0,
            cache_write=usage.cache_creation_input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
        )
        timing = replace(state.timing, finished_ns=time.monotonic_ns())
        u = state.usage
        total_in = u.input_tokens + u.cache_read + u.cache_write
        yield ModelEvent(
            ModelEventKind.USAGE,
            input_tokens=total_in,
            cached_tokens=u.cache_read,
            output_tokens=u.output_tokens,
        )
        yield AnthropicTurnEnd(
            ModelEventKind.DONE,
            input_tokens=total_in,
            cached_tokens=u.cache_read,
            output_tokens=u.output_tokens,
            content=tuple(cast(Mapping[str, Any], b.to_dict()) for b in message.content),
            stop_reason=message.stop_reason,
            message_id=message.id,
            timing=timing,
            cost_usd=estimate_cost_usd(
                request.model, u.input_tokens, u.cache_read, u.cache_write, u.output_tokens
            ),
            cache_write_tokens=u.cache_write,
        )


def thinking_type(model: str, thinking: str) -> str:
    """The API ``thinking.type`` for ``thinking`` on ``model``; any "off" spelling maps to the
    one the model accepts (``disabled`` for Haiku, ``between_tools`` otherwise)."""
    if thinking not in _OFF_VALUES:
        return thinking
    return "disabled" if "haiku" in model else "between_tools"


def _translate(event: Any, state: _CallState) -> Sequence[ModelEvent]:
    """Map one SDK stream event to zero or more normalised events."""
    kind = getattr(event, "type", "")
    now = time.monotonic_ns()
    if (
        kind in ("content_block_start", "content_block_delta")
        and state.timing.first_token_ns is None
    ):
        state.timing = replace(state.timing, first_token_ns=now)
    if kind == "content_block_start" and event.content_block.type == "tool_use":
        block = event.content_block
        return [ModelEvent(ModelEventKind.TOOL_CALL_START, call_id=block.id, tool_name=block.name)]
    if kind == "content_block_stop" and event.content_block.type == "tool_use":
        block = event.content_block
        if state.timing.first_tool_call_ns is None:
            state.timing = replace(state.timing, first_tool_call_ns=now)
        tool_input = block.input if isinstance(block.input, dict) else block.input.to_dict()
        return [
            ModelEvent(
                ModelEventKind.TOOL_CALL,
                call_id=block.id,
                tool_name=block.name,
                tool_input=tool_input,
            )
        ]
    if kind == "content_block_delta" and event.delta.type == "text_delta":
        return [ModelEvent(ModelEventKind.TEXT, text=event.delta.text)]
    return []


def _describe_error(exc: anthropic.APIError) -> str:
    """A loggable error string without request headers or keys."""
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    message = str(getattr(exc, "message", "")) or name
    return f"{name}({status}): {message}" if status else f"{name}: {message}"
