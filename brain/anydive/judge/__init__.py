"""Judges (A-6.4): a second opinion from evidence when an oracle cannot decide (D-10).

``make_judge`` builds the C-6 ``Judge`` for the ``judge`` role of C-9 config: a Decisions API
model (``api = "decisions"`` in the registry, e.g. ``openrouter:typesafe/jev-1.16``) becomes a
:class:`DecisionsJudge`; any chat model with images becomes a :class:`ChatJudge`.
"""

from __future__ import annotations

from anydive.config import Config, ConfigError, ModelRef
from anydive.interfaces import Judge
from anydive.judge.calls import JudgeCall
from anydive.judge.chat import ChatJudge, parse_verdict
from anydive.judge.claims import claim_text, readback_text
from anydive.judge.decisions import DecisionsJudge
from anydive.providers import make_decisions, make_provider
from anydive.providers.registry import Registry, load_registry

__all__ = [
    "ChatJudge",
    "DecisionsJudge",
    "JudgeCall",
    "claim_text",
    "is_decisions_model",
    "make_judge",
    "parse_verdict",
    "readback_text",
]


def is_decisions_model(ref: ModelRef | str, registry: Registry) -> bool:
    """True when the registry lists ``ref`` as a Decisions API model."""
    info = registry.get(ref)
    return info is not None and info.api == "decisions"


def make_judge(
    config: Config, ref: ModelRef | str | None = None, registry: Registry | None = None
) -> Judge:
    """The judge for ``ref`` (default: the configured ``judge`` role). Raises ConfigError."""
    model = ModelRef.parse(str(ref or config.models["judge"]))
    reg = registry or load_registry(config.home)
    if is_decisions_model(model, reg):
        if model.provider != "openrouter":
            raise ConfigError(f"{model}: the Decisions API is served by openrouter")
        return DecisionsJudge(make_decisions(config), model.model)
    return ChatJudge(make_provider(model, config, reg), model.model, provider_name=model.provider)
