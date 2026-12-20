"""Pick the planner for a model reference (A-6.2).

``anthropic:`` models get the Claude planner with the computer use toolset (D-4). Every other
chat model gets the generic function-tool planner, with the coordinate convention from the model
registry.
"""

from __future__ import annotations

from anydive.config import Config, ModelRef
from anydive.interfaces import Provider
from anydive.planner.claude import ClaudePlanner
from anydive.planner.generic import GenericPlanner
from anydive.providers.registry import Registry, load_registry

__all__ = ["make_planner"]


def make_planner(
    ref: ModelRef,
    provider: Provider,
    config: Config,
    *,
    target: str = "macos",
    registry: Registry | None = None,
) -> ClaudePlanner:
    """The planner for ``ref``, driving ``provider``."""
    keep = config.loop.keep_frames
    if ref.provider == "anthropic":
        return ClaudePlanner(provider, ref.model, target=target, keep_frames=keep)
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
