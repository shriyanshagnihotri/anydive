"""Configuration loader for contract C-9.

Settings come from two places, in this order of precedence:

1. Environment variables listed in C-9 (``ANYDIVE_*``, ``ANTHROPIC_API_KEY``,
   ``OPENROUTER_API_KEY``).
2. ``$ANYDIVE_HOME/anydive.toml`` for non-secret settings (models, capture, loop).

Keys are only ever read from the environment (D-12). A config file that contains
anything that looks like a key is rejected. ``repr`` and ``str`` of every object
here redact secrets, so a config can be logged safely.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

DEFAULT_EXECUTOR_URL: Final = "ws://127.0.0.1:7878/v0/session"
DEFAULT_HOME: Final = "~/.anydive"
CONFIG_FILENAME: Final = "anydive.toml"

#: Model roles known to version 0.1. Every role resolves to a model reference.
ROLES: Final = ("planner", "gate", "easy", "judge")

#: Defaults when only ``ANTHROPIC_API_KEY`` is set: every role is a Claude model (C-9).
CLAUDE_FALLBACK: Final[Mapping[str, str]] = MappingProxyType(
    {
        "planner": "anthropic:claude-sonnet-5-5",
        "gate": "anthropic:claude-haiku-5-5",
        "easy": "anthropic:claude-haiku-5-5",
        "judge": "anthropic:claude-sonnet-5-5",
    }
)

KNOWN_PROVIDERS: Final = frozenset({"anthropic", "openrouter", "openai"})
_PROVIDER_KEY_ENV: Final[Mapping[str, str]] = MappingProxyType(
    {
        "anthropic": "ANTHROPIC_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "openai": "OPENAI_API_KEY",
    }
)
_SECRET_HINTS: Final = ("key", "token", "secret", "password")
_TRUE: Final = frozenset({"1", "true", "yes", "on"})


class ConfigError(ValueError):
    """Raised when configuration is invalid. Messages never contain secret values."""


@dataclass(frozen=True, slots=True)
class Secret:
    """A secret string whose ``repr`` and ``str`` never reveal the value."""

    _value: str = field(repr=False)

    def reveal(self) -> str:
        """Return the raw value. Call only at the point of use (an HTTP header)."""
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    def __str__(self) -> str:
        return "***"

    def __bool__(self) -> bool:
        return bool(self._value)


@dataclass(frozen=True, slots=True)
class ModelRef:
    """A ``provider:model`` reference (C-9)."""

    provider: str
    model: str

    @classmethod
    def parse(cls, text: str) -> ModelRef:
        """Parse ``provider:model``. The model part may itself contain ``/`` or ``:``."""
        provider, sep, model = text.strip().partition(":")
        if not sep or not provider or not model:
            raise ConfigError(f"model reference must be 'provider:model', got {text!r}")
        if provider not in KNOWN_PROVIDERS:
            raise ConfigError(
                f"unknown provider {provider!r} in {text!r}; known: {sorted(KNOWN_PROVIDERS)}"
            )
        return cls(provider=provider, model=model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True, slots=True)
class CaptureConfig:
    """Capture options sent to the executor in ``ready`` (C-1)."""

    max_fps: int = 4
    max_width: int = 1280


@dataclass(frozen=True, slots=True)
class LoopConfig:
    """Loop tuning."""

    freshness_ms: int = 1500
    keep_frames: int = 3
    #: Route easy steps to the ``easy`` model (A-6.7). Off by default.
    route_easy: bool = False
    #: Fast model that carries out the steps the planner names (A-6.8). None: off.
    executor_model: ModelRef | None = None
    #: Fast model that plans first; Claude takes over on doubt (A-6.9). None: off.
    fast_planner: ModelRef | None = None
    #: Targets on which ``fast_planner`` is used. Not macOS by default: there Claude finishes
    #: short tasks in one burst and the fast planner only added turns (A-6.11 notes).
    fast_planner_targets: tuple[str, ...] = ("browser",)
    #: Targets on which the Claude planner thinks before it acts (adaptive thinking). On any
    #: other target it plans with thinking off, which starts each turn's first action sooner.
    think_targets: tuple[str, ...] = ("browser",)
    #: Repair episodes after a ``done`` whose checks did not pass (A-6.9). 0: none.
    max_repairs: int = 2
    #: Derive success criteria from the instruction when no assertions are given (A-6.9).
    derive_checks: bool = True
    #: Explore, compose and draw in checked layers for a drawing task (A-6.11, ADR-0021).
    compose_drawings: bool = True


@dataclass(frozen=True, slots=True)
class Config:
    """Resolved AnyDive configuration. Immutable; use :func:`dataclasses.replace` to derive."""

    home: Path
    executor_url: str = DEFAULT_EXECUTOR_URL
    executor_token: Secret | None = None
    anthropic_api_key: Secret | None = None
    openrouter_api_key: Secret | None = None
    openai_api_key: Secret | None = None
    policy_path: Path | None = None
    record: bool = False
    models: Mapping[str, ModelRef] = field(default_factory=lambda: MappingProxyType({}))
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    loop: LoopConfig = field(default_factory=LoopConfig)

    @property
    def runs_dir(self) -> Path:
        """Directory holding one subdirectory per run (C-7)."""
        return self.home / "runs"

    def key_for(self, provider: str) -> Secret | None:
        """Return the API key for ``provider``, or ``None`` when it is not configured."""
        return {
            "anthropic": self.anthropic_api_key,
            "openrouter": self.openrouter_api_key,
            "openai": self.openai_api_key,
        }.get(provider)

    def model_for(self, role: str) -> ModelRef:
        """Return the model configured for ``role``."""
        try:
            return self.models[role]
        except KeyError as exc:
            raise ConfigError(f"unknown model role {role!r}; known: {list(ROLES)}") from exc

    def is_remote_executor(self) -> bool:
        """True when the executor URL is not loopback (C-1 then requires TLS and a token)."""
        host = self.executor_url.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0]
        return host.strip("[]") not in {"127.0.0.1", "localhost", "::1"}


def _secret(env: Mapping[str, str], name: str) -> Secret | None:
    value = env.get(name, "").strip()
    return Secret(value) if value else None


def _check_no_secrets(data: Mapping[str, Any], path: str = "") -> None:
    for key, value in data.items():
        where = f"{path}.{key}" if path else key
        if any(hint in key.lower() for hint in _SECRET_HINTS):
            raise ConfigError(
                f"config file must not contain secrets (found '{where}'); "
                "set keys in the environment instead (D-12, C-9)"
            )
        if isinstance(value, Mapping):
            _check_no_secrets(value, where)


def _read_file(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    _check_no_secrets(data)
    return data


def _positive_int(section: Mapping[str, Any], name: str, default: int) -> int:
    value = section.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ConfigError(f"{name} must be a positive integer, got {value!r}")
    return value


def _count(section: Mapping[str, Any], name: str, default: int) -> int:
    value = section.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ConfigError(f"{name} must be a whole number of 0 or more, got {value!r}")
    return value


def _bool(section: Mapping[str, Any], name: str, default: bool = False) -> bool:
    value = section.get(name, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be true or false, got {value!r}")
    return value


def _names(section: Mapping[str, Any], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = section.get(name, list(default))
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f"{name} must be a list of names, got {value!r}")
    return tuple(value)


def _optional_model(
    section: Mapping[str, Any], name: str, available: frozenset[str]
) -> ModelRef | None:
    raw = section.get(name)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ConfigError(f"{name} must be a string 'provider:model'")
    ref = ModelRef.parse(raw)
    return ref if ref.provider in available else None


def _resolve_models(
    file_models: Mapping[str, Any], available: frozenset[str]
) -> Mapping[str, ModelRef]:
    unknown = set(file_models) - set(ROLES)
    if unknown:
        raise ConfigError(f"unknown model roles {sorted(unknown)}; known: {list(ROLES)}")
    resolved: dict[str, ModelRef] = {}
    for role in ROLES:
        raw = file_models.get(role)
        if raw is not None and not isinstance(raw, str):
            raise ConfigError(f"models.{role} must be a string 'provider:model'")
        ref = ModelRef.parse(raw) if raw else ModelRef.parse(CLAUDE_FALLBACK[role])
        if ref.provider not in available:
            # C-9: with only an Anthropic key, every role still resolves to Claude.
            ref = ModelRef.parse(CLAUDE_FALLBACK[role])
        resolved[role] = ref
    return MappingProxyType(resolved)


def load_config(env: Mapping[str, str] | None = None, config_file: Path | None = None) -> Config:
    """Load configuration from the environment and the optional TOML file.

    ``env`` defaults to :data:`os.environ`. ``config_file`` defaults to
    ``$ANYDIVE_HOME/anydive.toml``. Raises :class:`ConfigError` on invalid input.
    """
    source = os.environ if env is None else env
    home = Path(source.get("ANYDIVE_HOME") or DEFAULT_HOME).expanduser()
    data = _read_file(config_file if config_file is not None else home / CONFIG_FILENAME)

    keys = {name: _secret(source, var) for name, var in _PROVIDER_KEY_ENV.items()}
    available = frozenset(name for name, key in keys.items() if key)

    capture_section = data.get("capture", {})
    loop_section = data.get("loop", {})
    executor_section = data.get("executor", {})
    policy_raw = source.get("ANYDIVE_POLICY") or data.get("policy", {}).get("path")

    config = Config(
        home=home,
        executor_url=source.get("ANYDIVE_EXECUTOR_URL")
        or executor_section.get("url")
        or DEFAULT_EXECUTOR_URL,
        executor_token=_secret(source, "ANYDIVE_EXECUTOR_TOKEN"),
        anthropic_api_key=keys["anthropic"],
        openrouter_api_key=keys["openrouter"],
        openai_api_key=keys["openai"],
        policy_path=Path(policy_raw).expanduser() if policy_raw else None,
        record=source.get("ANYDIVE_RECORD", "").strip().lower() in _TRUE,
        models=_resolve_models(data.get("models", {}), available),
        capture=CaptureConfig(
            max_fps=_positive_int(capture_section, "max_fps", 4),
            max_width=_positive_int(capture_section, "max_width", 1280),
        ),
        loop=LoopConfig(
            freshness_ms=_positive_int(loop_section, "freshness_ms", 1500),
            keep_frames=_positive_int(loop_section, "keep_frames", 3),
            route_easy=_bool(loop_section, "route_easy"),
            executor_model=_optional_model(loop_section, "executor_model", available),
            fast_planner=_optional_model(loop_section, "fast_planner", available),
            fast_planner_targets=_names(loop_section, "fast_planner_targets", ("browser",)),
            think_targets=_names(loop_section, "think_targets", ("browser",)),
            max_repairs=_count(loop_section, "max_repairs", 2),
            derive_checks=_bool(loop_section, "derive_checks", True),
            compose_drawings=_bool(loop_section, "compose_drawings", True),
        ),
    )
    _validate(config)
    return config


def _validate(config: Config) -> None:
    if not config.executor_url.startswith(("ws://", "wss://")):
        raise ConfigError("ANYDIVE_EXECUTOR_URL must start with ws:// or wss://")
    if config.is_remote_executor():
        if not config.executor_url.startswith("wss://"):
            raise ConfigError("a non-loopback executor requires TLS (wss://) (C-1)")
        if not config.executor_token:
            raise ConfigError("a non-loopback executor requires ANYDIVE_EXECUTOR_TOKEN (C-1)")


__all__ = [
    "CLAUDE_FALLBACK",
    "DEFAULT_EXECUTOR_URL",
    "ROLES",
    "CaptureConfig",
    "Config",
    "ConfigError",
    "LoopConfig",
    "ModelRef",
    "Secret",
    "load_config",
]
