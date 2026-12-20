"""Model providers (A-6): OpenRouter / OpenAI chat, the Decisions API, and the model registry.

``make_provider(ref, config)`` returns the C-6 ``Provider`` for a ``provider:model`` reference:
Anthropic's own adapter for ``anthropic:`` (D-4), :class:`OpenRouterProvider` for
``openrouter:`` and, only when the registry entry is enabled and ``OPENAI_API_KEY`` is set,
for ``openai:`` (D-5).
"""

from __future__ import annotations

from anydive.config import Config, ConfigError, ModelRef
from anydive.interfaces import Provider
from anydive.providers.decisions import DecisionsClient
from anydive.providers.errors import (
    AuthError,
    BadRequest,
    NetworkError,
    ProviderError,
    RateLimited,
    ServerError,
    StreamError,
)
from anydive.providers.openrouter import OPENAI_BASE_URL, OpenRouterProvider, RetryPolicy
from anydive.providers.registry import (
    Capability,
    Check,
    ModelInfo,
    Registry,
    doctor,
    load_registry,
)

__all__ = [
    "AuthError",
    "BadRequest",
    "Capability",
    "Check",
    "DecisionsClient",
    "ModelInfo",
    "NetworkError",
    "OpenRouterProvider",
    "ProviderError",
    "RateLimited",
    "Registry",
    "RetryPolicy",
    "ServerError",
    "StreamError",
    "doctor",
    "load_registry",
    "make_decisions",
    "make_provider",
]


def make_provider(
    ref: ModelRef | str, config: Config, registry: Registry | None = None
) -> Provider:
    """The chat ``Provider`` for ``ref``. Raises :class:`ConfigError` when it cannot be built."""
    model = ModelRef.parse(ref) if isinstance(ref, str) else ref
    reg = registry or load_registry(config.home)
    key = config.key_for(model.provider)
    if not key:
        raise ConfigError(f"{model} needs the {model.provider} API key (C-9)")
    info = reg.get(model)
    if info is not None and info.api != "chat":
        raise ConfigError(f"{model} is a {info.api} model, not a chat model")
    if model.provider == "anthropic":
        from anydive.planner.anthropic import AnthropicProvider

        return AnthropicProvider(key)
    if model.provider == "openai":
        if info is None or not info.enabled:
            raise ConfigError(f"{model} is not enabled in the model registry (D-5)")
        return OpenRouterProvider(key, registry=reg, base_url=OPENAI_BASE_URL)
    if model.provider == "openrouter":
        return OpenRouterProvider(key, registry=reg)
    raise ConfigError(f"no provider for {model}")


def make_decisions(config: Config) -> DecisionsClient:
    """The Decisions API client; needs ``OPENROUTER_API_KEY``."""
    key = config.key_for("openrouter")
    if not key:
        raise ConfigError("the Decisions API needs OPENROUTER_API_KEY (C-9)")
    return DecisionsClient(key)
