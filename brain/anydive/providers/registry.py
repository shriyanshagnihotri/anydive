"""Model registry (A-6.5): capability flags and prices per model, read from data.

The built-in table is ``models.toml`` next to this module. ``$ANYDIVE_HOME/models.toml`` may add
entries or replace one with the same ``ref``. Nothing here makes a network call; :func:`doctor`
checks the configured roles against the registry and the keys in the environment.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from anydive.config import ROLES, Config, ConfigError, ModelRef

__all__ = [
    "Capability",
    "Check",
    "ModelInfo",
    "Registry",
    "doctor",
    "load_registry",
]

REGISTRY_FILENAME: Final = "models.toml"
_APIS: Final = frozenset({"chat", "decisions"})
_COORDS: Final = frozenset({"pixels", "norm1000", "fraction"})


class Capability(StrEnum):
    """Capabilities a role or step may require of a model."""

    IMAGE = "image"
    VIDEO = "video"
    TOOL_CALLS = "tool_calls"
    NATIVE_COMPUTER = "native_computer"
    PARALLEL_TOOLS = "parallel_tools"
    DECISIONS = "decisions"


#: What each C-9 role needs. The planner and easy roles drive the screen through tool calls; the
#: judge reads frames; the gate reads text (and a frame when it has one).
ROLE_NEEDS: Final[Mapping[str, frozenset[Capability]]] = MappingProxyType(
    {
        "planner": frozenset({Capability.IMAGE, Capability.TOOL_CALLS}),
        "easy": frozenset({Capability.IMAGE, Capability.TOOL_CALLS}),
        "judge": frozenset({Capability.IMAGE}),
        "gate": frozenset(),
    }
)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """One registry entry."""

    ref: ModelRef
    family: str
    api: str = "chat"
    enabled: bool = True
    image: bool = False
    video: bool = False
    tool_calls: bool = False
    native_computer: bool = False
    parallel_tools: bool = False
    coords: str = "pixels"
    price_in: float | None = None
    price_out: float | None = None
    price_cached: float | None = None
    request: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    verified: str = ""

    @property
    def capabilities(self) -> frozenset[Capability]:
        """The capability flags that are set."""
        flags = {
            Capability.IMAGE: self.image,
            Capability.VIDEO: self.video,
            Capability.TOOL_CALLS: self.tool_calls,
            Capability.NATIVE_COMPUTER: self.native_computer,
            Capability.PARALLEL_TOOLS: self.parallel_tools,
            Capability.DECISIONS: self.api == "decisions",
        }
        return frozenset(cap for cap, on in flags.items() if on)

    def has(self, needs: Iterable[Capability]) -> bool:
        """True when every capability in ``needs`` is present."""
        return frozenset(needs) <= self.capabilities

    def cost_usd(self, input_tokens: int, cached_tokens: int, output_tokens: int) -> float | None:
        """Estimated cost from registry prices; ``input_tokens`` includes cached tokens."""
        if self.price_in is None or self.price_out is None:
            return None
        cached_price = self.price_cached if self.price_cached is not None else self.price_in
        fresh = max(0, input_tokens - cached_tokens)
        total = (
            fresh * self.price_in + cached_tokens * cached_price + output_tokens * self.price_out
        )
        return round(total / 1_000_000, 8)


class Registry:
    """Model entries by ``provider:model`` reference."""

    def __init__(self, models: Iterable[ModelInfo]) -> None:
        self._by_ref: dict[str, ModelInfo] = {}
        for info in models:
            self._by_ref[str(info.ref)] = info

    def __contains__(self, ref: object) -> bool:
        return str(ref) in self._by_ref

    def __iter__(self) -> Any:
        return iter(self._by_ref.values())

    def __len__(self) -> int:
        return len(self._by_ref)

    def get(self, ref: str | ModelRef) -> ModelInfo | None:
        """The entry for ``ref``, or None when the registry does not know it."""
        return self._by_ref.get(str(ref))

    def require(self, ref: str | ModelRef) -> ModelInfo:
        """The entry for ``ref``; raises :class:`ConfigError` when unknown."""
        info = self.get(ref)
        if info is None:
            raise ConfigError(f"model {ref} is not in the model registry (models.toml)")
        return info

    def find_model(self, model: str) -> ModelInfo | None:
        """The entry whose model part (without provider) is ``model``, if exactly one."""
        hits = [i for i in self._by_ref.values() if i.ref.model == model]
        return hits[0] if len(hits) == 1 else None

    def usable(self, needs: Iterable[Capability], providers: Iterable[str]) -> list[ModelInfo]:
        """Enabled models that have ``needs`` and whose provider is in ``providers``."""
        allowed = frozenset(providers)
        req = frozenset(needs)
        return [
            i
            for i in self._by_ref.values()
            if i.enabled and i.ref.provider in allowed and i.has(req)
        ]


def _parse_entry(raw: Mapping[str, Any], source: str) -> ModelInfo:
    if not isinstance(raw.get("ref"), str):
        raise ConfigError(f"{source}: every [[model]] needs ref = 'provider:model'")
    ref = ModelRef.parse(raw["ref"])
    api = str(raw.get("api", "chat"))
    coords = str(raw.get("coords", "pixels"))
    if api not in _APIS:
        raise ConfigError(f"{source}: {ref}: api must be one of {sorted(_APIS)}")
    if coords not in _COORDS:
        raise ConfigError(f"{source}: {ref}: coords must be one of {sorted(_COORDS)}")
    request = raw.get("request", {})
    if not isinstance(request, Mapping):
        raise ConfigError(f"{source}: {ref}: request must be a table")
    for key in ("model", "messages", "tools", "stream"):
        if key in request:
            raise ConfigError(f"{source}: {ref}: request must not set {key!r}")

    def flag(name: str, default: bool = False) -> bool:
        value = raw.get(name, default)
        if not isinstance(value, bool):
            raise ConfigError(f"{source}: {ref}: {name} must be true or false")
        return value

    def price(name: str) -> float | None:
        value = raw.get(name)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ConfigError(f"{source}: {ref}: {name} must be a non-negative number")
        return float(value)

    return ModelInfo(
        ref=ref,
        family=str(raw.get("family", ref.provider)),
        api=api,
        enabled=flag("enabled", True),
        image=flag("image"),
        video=flag("video"),
        tool_calls=flag("tool_calls"),
        native_computer=flag("native_computer"),
        parallel_tools=flag("parallel_tools"),
        coords=coords,
        price_in=price("price_in"),
        price_out=price("price_out"),
        price_cached=price("price_cached"),
        request=MappingProxyType(dict(request)),
        verified=str(raw.get("verified", "")),
    )


def _parse(text: str, source: str) -> list[ModelInfo]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {source}: {exc}") from exc
    entries = data.get("model", [])
    if not isinstance(entries, list):
        raise ConfigError(f"{source}: use [[model]] tables")
    return [_parse_entry(e, source) for e in entries]


def load_registry(home: Path | None = None, extra: Path | None = None) -> Registry:
    """The built-in registry, overlaid with ``$ANYDIVE_HOME/models.toml`` and then ``extra``."""
    builtin = resources.files("anydive.providers").joinpath(REGISTRY_FILENAME).read_text("utf-8")
    models = _parse(builtin, "built-in models.toml")
    for path in (home / REGISTRY_FILENAME if home else None, extra):
        if path is not None and path.is_file():
            models.extend(_parse(path.read_text("utf-8"), str(path)))
    return Registry(models)


# --- doctor -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Check:
    """One doctor line: ``ok`` is True (fine), False (broken) or None (warning)."""

    name: str
    ok: bool | None
    detail: str


def _keys(config: Config) -> frozenset[str]:
    return frozenset(p for p in ("anthropic", "openrouter", "openai") if config.key_for(p))


def doctor(config: Config, registry: Registry) -> list[Check]:
    """Check every configured role against the registry and the available keys.

    Never makes a network call and never prints a key.
    """
    checks: list[Check] = []
    keys = _keys(config)
    for provider in ("anthropic", "openrouter", "openai"):
        state = "set" if provider in keys else "not set"
        checks.append(Check(f"key {provider}", provider in keys or None, state))
    planner_family: str | None = None
    for role in ROLES:
        ref = config.models.get(role)
        if ref is None:
            checks.append(Check(f"role {role}", False, "no model resolved"))
            continue
        checks.append(_role_check(role, ref, registry, keys))
        info = registry.get(ref)
        if role == "planner" and info is not None:
            planner_family = info.family
    judge = registry.get(config.models["judge"]) if "judge" in config.models else None
    if judge is not None and planner_family is not None and judge.family == planner_family:
        candidates = registry.usable(ROLE_NEEDS["judge"], keys)
        candidates.sort(key=lambda i: Capability.DECISIONS not in i.capabilities)
        others = [str(i.ref) for i in candidates if i.family != planner_family]
        hint = f"; a different family is available: {others[0]}" if others else ""
        checks.append(
            Check("judge family", None, f"judge and planner are both {judge.family}{hint}")
        )
    return checks


def _role_check(role: str, ref: ModelRef, registry: Registry, keys: frozenset[str]) -> Check:
    info = registry.get(ref)
    if info is None:
        return Check(f"role {role}", None, f"{ref} is not in the registry; capabilities unknown")
    if ref.provider not in keys:
        return Check(f"role {role}", False, f"{ref} needs the {ref.provider} key")
    if not info.enabled:
        return Check(f"role {role}", False, f"{ref} is disabled in the registry")
    missing = sorted(str(c) for c in ROLE_NEEDS.get(role, frozenset()) - info.capabilities)
    if missing:
        return Check(f"role {role}", False, f"{ref} lacks {', '.join(missing)}")
    return Check(f"role {role}", True, str(ref))


def format_checks(checks: Sequence[Check]) -> str:
    """Doctor output, one line per check."""
    marks = {True: "ok  ", False: "FAIL", None: "warn"}
    return "\n".join(f"[{marks[c.ok]}] {c.name}: {c.detail}" for c in checks)
