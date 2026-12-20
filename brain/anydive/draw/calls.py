"""One tool-call model request for the drawing phase, billed and traced like a judge's call."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from anydive.interfaces import ModelEventKind, ModelRequest, Provider
from anydive.judge.calls import CallLog, JudgeCall

__all__ = ["ToolCaller"]

log = logging.getLogger(__name__)


class ToolCaller:
    """Calls one model and returns the input of the named tool call, or None."""

    def __init__(self, provider: Provider, model: str, provider_name: str = "anthropic") -> None:
        self._provider, self.model, self._provider_name = provider, model, provider_name
        self.calls = CallLog()
        #: Cost of every call so far, in USD.
        self.spent_usd = 0.0

    def drain_model_calls(self) -> list[JudgeCall]:
        return self.calls.drain()

    async def call(
        self,
        system: str,
        content: list[dict[str, Any]],
        tool: Mapping[str, Any],
        *,
        max_tokens: int = 2000,
        effort: str = "low",
        role: str = "planner",
    ) -> Mapping[str, Any] | None:
        request = ModelRequest(
            role=role,
            model=self.model,
            system=system,
            messages=[{"role": "user", "content": content}],
            tools=[tool],
            max_tokens=max_tokens,
            metadata={"effort": effort},
        )
        started = CallLog.now()
        found: Mapping[str, Any] | None = None
        usage: dict[str, Any] = {}
        error: str | None = None
        try:
            async for event in await self._provider.stream(request):
                if event.kind is ModelEventKind.TOOL_CALL and event.tool_name == tool["name"]:
                    found = event.tool_input or {}
                elif event.kind is ModelEventKind.ERROR:
                    error = event.error or "model call failed"
                elif event.kind in (ModelEventKind.USAGE, ModelEventKind.DONE):
                    usage = {
                        "input_tokens": event.input_tokens or usage.get("input_tokens", 0),
                        "cached_tokens": event.cached_tokens or usage.get("cached_tokens", 0),
                        "output_tokens": event.output_tokens or usage.get("output_tokens", 0),
                        "cost_usd": getattr(event, "cost_usd", None) or usage.get("cost_usd"),
                    }
        except Exception as exc:  # a failed drawing call falls back to the planner
            error = f"{type(exc).__name__}: {exc}"
        cost = usage.get("cost_usd")
        self.spent_usd += float(cost or 0.0)
        self.calls.add(
            JudgeCall(
                self._provider_name,
                self.model,
                started,
                CallLog.now(),
                int(usage.get("input_tokens") or 0),
                int(usage.get("cached_tokens") or 0),
                int(usage.get("output_tokens") or 0),
                cost,
                error,
            )
        )
        if error:
            log.warning("%s call failed: %s", tool["name"], error)
        return found
