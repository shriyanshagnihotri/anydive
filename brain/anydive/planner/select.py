"""Pick the planner for a model reference (A-6.2).

``anthropic:`` models get the Claude planner with the computer use toolset (D-4). Every other
chat model gets the generic function-tool planner, with the coordinate convention from the model
registry.
"""

from __future__ import annotations

from anydive.config import Config, ModelRef
from anydive.interfaces import Provider
from anydive.planner.anthropic import META_THINKING, THINKING_OFF
from anydive.planner.claude import ClaudePlanner
from anydive.planner.generic import GenericPlanner
from anydive.planner.tools import system_prompt
from anydive.providers.registry import Registry, load_registry

__all__ = ["claude_metadata", "make_planner"]


def claude_metadata(config: Config, target: str) -> dict[str, str] | None:
    """Request metadata for a Claude planner on ``target``: thinking is off unless
    ``[loop] think_targets`` names the target."""
    return None if target in config.loop.think_targets else {META_THINKING: THINKING_OFF}


def make_planner(
    ref: ModelRef,
    provider: Provider,
    config: Config,
    *,
    target: str = "macos",
    registry: Registry | None = None,
    checked: bool = False,
) -> ClaudePlanner:
    """The planner for ``ref``, driving ``provider``. ``checked``: the run has assertions that an
    oracle checks after ``finish``, so the Claude planner may finish without an inspect-only
    turn when the screenshot shows the result (A-6.7)."""
    keep = config.loop.keep_frames
    if ref.provider == "anthropic":
        return ClaudePlanner(
            provider,
            ref.model,
            target=target,
            keep_frames=keep,
            system=system_prompt(target, checked=checked),
            metadata=claude_metadata(config, target),
        )
    info = (registry or load_registry(config.home)).get(ref)
    coords = info.coords if info is not None else "pixels"
    return GenericPlanner(
        provider,
        ref.model,
        target=target,
        keep_frames=keep,
        coords=coords,
        provider_name=ref.provider,
    )
