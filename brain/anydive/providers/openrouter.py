"""OpenRouter provider on the OpenAI-compatible chat completions API (A-6.1, D-5).

Implements C-6 ``Provider``. The planner builds requests in the provider-neutral shape used
across the brain (Anthropic-style content blocks: ``text``, ``image``, ``tool_use``,
``tool_result``; tools as ``{name, description, input_schema}``). This adapter translates them to
chat completions, streams the answer and normalises it back:

- ``TOOL_CALL_START`` when a tool call's id and name first arrive;
- ``TOOL_CALL`` when its arguments are complete, which is when the next call starts or the
  choice finishes (so the first call of a batch is ready before the model has written the rest);
- ``TEXT`` for visible text (reasoning is not surfaced);
- ``USAGE`` once, then an :class:`~anydive.planner.anthropic.AnthropicTurnEnd` (kind ``DONE``)
  whose ``content`` holds the answer as ``text`` and ``tool_use`` blocks, so the same planner code
  can replay it next turn.

Cost comes from OpenRouter's ``usage.cost`` when present, else from registry prices. Errors are
typed (:mod:`.errors`); a request that fails before any event (connection error, 408, 429, 5xx)
is retried with exponential backoff and jitter, honouring ``Retry-After``. A failure after events
were sent becomes one ``ERROR`` event. The same class talks to OpenAI's API when constructed with
:data:`OPENAI_BASE_URL` (optional provider, off unless configured; D-5).
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

import httpx2

from anydive.config import Secret
from anydive.interfaces import ModelEvent, ModelEventKind, ModelRequest
from anydive.planner.anthropic import AnthropicTurnEnd, CallTiming
from anydive.providers.errors import (
    NetworkError,
    ProviderError,
    RateLimited,
    StreamError,
    error_for_status,
    error_text,
    retry_after,
)
from anydive.providers.registry import ModelInfo, Registry

__all__ = [
    "OPENAI_BASE_URL",
    "OPENROUTER_BASE_URL",
    "OpenRouterProvider",
    "RetryPolicy",
    "to_chat_messages",
    "to_chat_tools",
]

OPENROUTER_BASE_URL: Final = "https://openrouter.ai/api/v1"
OPENAI_BASE_URL: Final = "https://api.openai.com/v1"
_FINISH: Final[Mapping[str, str]] = {
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "refusal",
}
#: Key of a tool input whose JSON arguments could not be parsed; planners treat it as invalid.
INVALID_ARGS: Final = "_invalid_arguments"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Retries of a request that failed before its first event."""

    attempts: int = 3
    base_s: float = 0.4
    max_s: float = 4.0

    def delay(self, attempt: int, hint: float | None = None) -> float:
        """Backoff before retry number ``attempt`` (1-based), at most ``max_s``."""
        if hint is not None:
            return min(self.max_s, max(0.0, hint))
        jitter = random.uniform(0.0, self.base_s)  # noqa: S311 - not cryptographic
        return min(self.max_s, self.base_s * 2 ** (attempt - 1) + jitter)


# --- request translation ----------------------------------------------------------------------


def _data_url(block: Mapping[str, Any]) -> str:
    source = block.get("source", {})
    if source.get("type") == "url":
        return str(source.get("url"))
    return f"data:{source.get('media_type', 'image/png')};base64,{source.get('data', '')}"


def _image_part(block: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": _data_url(block)}}


def _split_result(content: Any) -> tuple[str, list[dict[str, Any]]]:
    """Text and image parts of a ``tool_result`` content."""
    if isinstance(content, str):
        return content, []
    texts: list[str] = []
    images: list[dict[str, Any]] = []
    for block in content or ():
        if not isinstance(block, Mapping):
            continue
        if block.get("type") == "text":
            texts.append(str(block.get("text", "")))
        elif block.get("type") == "image":
            images.append(_image_part(block))
    return "\n".join(texts), images


def _user(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"role": "user", "content": content}]
    out: list[dict[str, Any]] = []
    parts: list[dict[str, Any]] = []
    for block in content:
        kind = block.get("type")
        if kind == "tool_result":
            text, images = _split_result(block.get("content"))
            if block.get("is_error"):
                text = f"ERROR: {text}"
            if images:
                text = (text + "\n" if text else "") + "(image attached in the next message)"
                parts.append(
                    {"type": "text", "text": f"Image from tool call {block['tool_use_id']}:"}
                )
                parts.extend(images)
            out.append(
                {"role": "tool", "tool_call_id": block["tool_use_id"], "content": text or "OK"}
            )
        elif kind == "text":
            parts.append({"type": "text", "text": str(block.get("text", ""))})
        elif kind == "image":
            parts.append(_image_part(block))
    if parts:
        out.append({"role": "user", "content": parts})
    return out


def _assistant(content: Any) -> dict[str, Any]:
    if isinstance(content, str):
        return {"role": "assistant", "content": content}
    texts: list[str] = []
    calls: list[dict[str, Any]] = []
    for block in content:
        if block.get("type") == "text":
            texts.append(str(block.get("text", "")))
        elif block.get("type") == "tool_use":
            calls.append(
                {
                    "id": block["id"],
                    "type": "function",
                    "function": {
                        "name": block["name"],
                        "arguments": json.dumps(block.get("input") or {}, separators=(",", ":")),
                    },
                }
            )
    message: dict[str, Any] = {"role": "assistant", "content": "".join(texts) or None}
    if calls:
        message["tool_calls"] = calls
    elif message["content"] is None:
        message["content"] = ""
    return message


def to_chat_messages(system: str, messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Neutral (Anthropic-style) messages as chat completion messages."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    for message in messages:
        if message.get("role") == "assistant":
            out.append(_assistant(message.get("content", "")))
        else:
            out.extend(_user(message.get("content", "")))
    return out


def to_chat_tools(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Neutral tool definitions as chat completion function tools.

    Anthropic toolsets (entries with a ``type``) cannot be expressed and raise ``ValueError``.
    """
    out: list[dict[str, Any]] = []
    for tool in tools:
        if "type" in tool and tool.get("type") != "function":
            raise ValueError(f"tool type {tool['type']!r} needs the Anthropic provider")
        out.append(
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
                },
            }
        )
    return out


# --- streaming --------------------------------------------------------------------------------


@dataclass(slots=True)
class _Call:
    index: int
    id: str
    name: str = ""
    args: str = ""
    started: bool = False
    done: bool = False


@dataclass(slots=True)
class _State:
    timing: CallTiming
    text: list[str] = field(default_factory=list)
    calls: list[_Call] = field(default_factory=list)
    finish: str | None = None
    usage: Mapping[str, Any] = field(default_factory=dict)
    gen_id: str | None = None
    upstream: str | None = None


def _parse_args(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {INVALID_ARGS: raw[:500]}
    return value if isinstance(value, dict) else {INVALID_ARGS: raw[:500]}


class OpenRouterProvider:
    """C-6 ``Provider`` for chat-completion models on OpenRouter (or OpenAI's API).

    ``registry`` supplies per-model request extras (routing preferences such as
    ``provider.sort = "latency"``, reasoning settings) and prices. ``client`` injects an
    ``httpx2.AsyncClient`` (tests use a mock transport).
    """

    def __init__(
        self,
        api_key: Secret | None,
        *,
        registry: Registry | None = None,
        base_url: str = OPENROUTER_BASE_URL,
        client: httpx2.AsyncClient | None = None,
        retry: RetryPolicy | None = None,
        timeout_s: float = 60.0,
        parallel_tool_calls: bool = True,
        provider_name: str | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("an API key is required (OPENROUTER_API_KEY or OPENAI_API_KEY, C-9)")
        self._key = api_key
        self._registry = registry
        self._base = base_url.rstrip("/")
        self._openai = self._base == OPENAI_BASE_URL
        self._name = provider_name or ("openai" if self._openai else "openrouter")
        self._client = client or httpx2.AsyncClient(timeout=timeout_s)
        self._retry = retry or RetryPolicy()
        self._parallel = parallel_tool_calls

    def info(self, model: str) -> ModelInfo | None:
        """The registry entry for ``model`` on this provider, if any."""
        return self._registry.get(f"{self._name}:{model}") if self._registry else None

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        """Start one streaming call; iterate the returned iterator for its events."""
        return self._events(request)

    def build_body(self, request: ModelRequest) -> dict[str, Any]:
        """The JSON body of the chat completion request (public for tests and recording)."""
        body: dict[str, Any] = {
            "model": request.model,
            "stream": True,
            "messages": to_chat_messages(request.system, request.messages),
        }
        if self._openai:
            body["max_completion_tokens"] = request.max_tokens
            body["stream_options"] = {"include_usage": True}
        else:
            body["max_tokens"] = request.max_tokens
            body["usage"] = {"include": True}
        if request.tools:
            body["tools"] = to_chat_tools(request.tools)
            info = self.info(request.model)
            if self._parallel and (info is None or info.parallel_tools):
                body["parallel_tool_calls"] = True
        info = self.info(request.model)
        if info is not None:
            for key, value in info.request.items():
                if self._openai and key in ("provider", "usage"):
                    continue
                body.setdefault(key, _plain(value))
        return body

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key.reveal()}"
        if not self._openai:
            headers["X-Title"] = "AnyDive"
        return headers

    async def _events(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        body = self.build_body(request)
        state = _State(CallTiming(started_ns=time.monotonic_ns()))
        attempt = 0
        while True:
            attempt += 1
            try:
                async for event in self._attempt(body, state):
                    yield event
                break
            except ProviderError as exc:
                if not exc.retryable or attempt >= self._retry.attempts:
                    yield ModelEvent(ModelEventKind.ERROR, error=exc.describe())
                    return
                hint = exc.retry_after_s if isinstance(exc, RateLimited) else None
                await asyncio.sleep(self._retry.delay(attempt, hint))
                state = _State(CallTiming(started_ns=state.timing.started_ns))
        yield self._usage_event(state)
        yield self._done(request, state)

    async def _attempt(self, body: Mapping[str, Any], state: _State) -> AsyncIterator[ModelEvent]:
        """One HTTP attempt. Raises a retryable error only before its first event."""
        url = f"{self._base}/chat/completions"
        sent = False
        try:
            async with self._client.stream("POST", url, json=body, headers=self._headers()) as resp:
                if resp.status_code != 200:
                    raw = (await resp.aread()).decode("utf-8", "replace")
                    raise error_for_status(
                        resp.status_code, error_text(raw), retry_after(resp.headers)
                    )
                async for line in resp.aiter_lines():
                    for event in self._line(line, state):
                        sent = True
                        yield event
        except ProviderError as exc:
            if sent:
                raise StreamError(f"stream failed after it started: {exc}") from exc
            raise
        except (httpx2.TimeoutException, httpx2.TransportError) as exc:
            if sent:
                raise StreamError(f"stream broke: {type(exc).__name__}") from exc
            raise NetworkError(type(exc).__name__) from exc
        for event in self._close_calls(state):
            yield event

    def _line(self, line: str, state: _State) -> list[ModelEvent]:
        if not line.startswith("data:"):
            return []  # SSE comments (": OPENROUTER PROCESSING") and blank lines
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            return []
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError:
            return []
        if "error" in chunk:
            err = chunk["error"] if isinstance(chunk["error"], Mapping) else {}
            code = err.get("code")
            status = code if isinstance(code, int) else None
            message = str(err.get("message", "stream error"))[:300]
            raise StreamError(message, status)
        state.gen_id = state.gen_id or chunk.get("id")
        state.upstream = chunk.get("provider") or state.upstream
        if chunk.get("usage"):
            state.usage = chunk["usage"]
        events: list[ModelEvent] = []
        for choice in chunk.get("choices") or ():
            events.extend(self._delta(choice, state))
        return events

    def _delta(self, choice: Mapping[str, Any], state: _State) -> list[ModelEvent]:
        now = time.monotonic_ns()
        delta = choice.get("delta") or {}
        events: list[ModelEvent] = []
        if state.timing.first_token_ns is None and (
            delta.get("content") or delta.get("tool_calls") or delta.get("reasoning")
        ):
            state.timing = replace(state.timing, first_token_ns=now)
        if delta.get("content"):
            state.text.append(str(delta["content"]))
            events.append(ModelEvent(ModelEventKind.TEXT, text=str(delta["content"])))
        for part in delta.get("tool_calls") or ():
            events.extend(self._tool_part(part, state))
        if choice.get("finish_reason"):
            state.finish = str(choice["finish_reason"])
            events.extend(self._close_calls(state))
        return events

    def _tool_part(self, part: Mapping[str, Any], state: _State) -> list[ModelEvent]:
        index = int(part.get("index", 0))
        fn = part.get("function") or {}
        call_id = part.get("id")
        same = [c for c in state.calls if c.index == index and not c.done]
        current = same[-1] if same else None
        events: list[ModelEvent] = []
        if current is None or (call_id and call_id != current.id):
            # A new call: every earlier call is complete now.
            events.extend(self._close_calls(state))
            current = _Call(index=index, id=str(call_id or f"call_{len(state.calls) + 1}"))
            state.calls.append(current)
        current.name += str(fn.get("name") or "")
        current.args += str(fn.get("arguments") or "")
        if not current.started and current.name:
            current.started = True
            events.append(
                ModelEvent(
                    ModelEventKind.TOOL_CALL_START, call_id=current.id, tool_name=current.name
                )
            )
        return events

    def _close_calls(self, state: _State) -> list[ModelEvent]:
        events: list[ModelEvent] = []
        for call in state.calls:
            if call.done:
                continue
            call.done = True
            if not call.started:
                call.started = True
                events.append(
                    ModelEvent(ModelEventKind.TOOL_CALL_START, call_id=call.id, tool_name=call.name)
                )
            if state.timing.first_tool_call_ns is None:
                state.timing = replace(state.timing, first_tool_call_ns=time.monotonic_ns())
            events.append(
                ModelEvent(
                    ModelEventKind.TOOL_CALL,
                    call_id=call.id,
                    tool_name=call.name,
                    tool_input=_parse_args(call.args),
                )
            )
        return events

    def _tokens(self, state: _State) -> tuple[int, int, int]:
        usage = state.usage
        details = usage.get("prompt_tokens_details") or {}
        cached = int(details.get("cached_tokens") or 0)
        return (
            int(usage.get("prompt_tokens") or 0),
            cached,
            int(usage.get("completion_tokens") or 0),
        )

    def _usage_event(self, state: _State) -> ModelEvent:
        tokens_in, cached, tokens_out = self._tokens(state)
        return ModelEvent(
            ModelEventKind.USAGE,
            input_tokens=tokens_in,
            cached_tokens=cached,
            output_tokens=tokens_out,
        )

    def _done(self, request: ModelRequest, state: _State) -> AnthropicTurnEnd:
        tokens_in, cached, tokens_out = self._tokens(state)
        content: list[Mapping[str, Any]] = []
        text = "".join(state.text)
        if text:
            content.append({"type": "text", "text": text})
        for call in state.calls:
            content.append(
                {
                    "type": "tool_use",
                    "id": call.id,
                    "name": call.name,
                    "input": _parse_args(call.args),
                }
            )
        cost = state.usage.get("cost")
        if not isinstance(cost, int | float) or isinstance(cost, bool):
            info = self.info(request.model)
            cost = info.cost_usd(tokens_in, cached, tokens_out) if info else None
        return AnthropicTurnEnd(
            ModelEventKind.DONE,
            input_tokens=tokens_in,
            cached_tokens=cached,
            output_tokens=tokens_out,
            content=tuple(content),
            stop_reason=_FINISH.get(state.finish or "", state.finish),
            message_id=state.gen_id,
            timing=replace(state.timing, finished_ns=time.monotonic_ns()),
            cost_usd=float(cost) if cost is not None else None,
        )

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()


def _plain(value: Any) -> Any:
    """Registry values (read-only mappings) as plain JSON values."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value
