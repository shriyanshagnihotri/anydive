"""C-8 policy files: loading, validation and the decisions they imply (A-7.1).

A policy is a YAML file (``policy/default.yaml``, ``policy/ci.yaml``). It is read once, from a
path the person chose (``--policy``, ``ANYDIVE_POLICY``) or the packaged default, and is frozen
afterwards. Nothing seen on screen, heard, or written by a model can change it (C-8).

Validation is strict: an unknown key, class or mode is an error, because a typo in a safety file
must not silently weaken it.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any, Final

from anydive.proto import AllowList, AppWindowList, HardRules

__all__ = [
    "ASK_BY_DEFAULT",
    "DENY_BY_DEFAULT",
    "ActionClass",
    "AllowRules",
    "Policy",
    "PolicyBudgets",
    "PolicyError",
    "Preapproval",
    "RiskCheck",
    "domain_allowed",
    "load_policy",
    "parse_policy",
    "policy_path",
]

#: Environment variable naming a policy file (C-9).
POLICY_ENV: Final = "ANYDIVE_POLICY"


class PolicyError(ValueError):
    """The policy file is missing or invalid. The run must not start."""


class ActionClass(StrEnum):
    """C-8 action classes. The gate assigns zero or more to each command."""

    SUBMIT_FORM = "submit_form"
    SEND_MESSAGE = "send_message"
    DELETE = "delete"
    PURCHASE = "purchase"
    PERMISSION_CHANGE = "permission_change"
    LEAVE_ALLOWLIST = "leave_allowlist"
    TYPE_SECRET = "type_secret"  # noqa: S105 - a class name, not a secret
    SECURITY_SETTINGS = "security_settings"


ASK_BY_DEFAULT: Final = (
    ActionClass.SUBMIT_FORM,
    ActionClass.SEND_MESSAGE,
    ActionClass.DELETE,
    ActionClass.PURCHASE,
    ActionClass.PERMISSION_CHANGE,
    ActionClass.LEAVE_ALLOWLIST,
)
DENY_BY_DEFAULT: Final = (ActionClass.TYPE_SECRET, ActionClass.SECURITY_SETTINGS)

#: Classes no policy may allow or preapprove: the agent never types secrets (DR-8).
_ALWAYS_DENIED: Final = frozenset({ActionClass.TYPE_SECRET})

_TOP_KEYS: Final = frozenset(
    {
        "version",
        "mode",
        "allow",
        "exclude_from_capture",
        "ask",
        "deny",
        "preapproved",
        "budgets",
        "approval_timeout_s",
        "probe",
        "risk_check",
    }
)
_MODES: Final = frozenset({"interactive", "ci"})


def domain_allowed(host: str, domains: Iterable[str]) -> bool:
    """True when ``host`` is in ``domains``; a leading ``*.`` matches any subdomain. Same rule
    as the executor's hard rules, so brain and executor agree."""
    host = host.lower().rstrip(".")
    if not host:
        return False
    for d in domains:
        d = d.lower()
        if d == host or (d.startswith("*.") and host.endswith(d[1:])):
            return True
    return False


@dataclass(frozen=True, slots=True)
class AllowRules:
    """Apps and domains the agent may use. An empty list means none."""

    apps: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()

    def app_allowed(self, app: str) -> bool:
        """Case-insensitive app name match."""
        return app.casefold() in {a.casefold() for a in self.apps}

    def domain_allowed(self, host: str) -> bool:
        """See :func:`domain_allowed`."""
        return domain_allowed(host, self.domains)


@dataclass(frozen=True, slots=True)
class Preapproval:
    """An ``ask`` class that needs no human, optionally only in some apps or domains."""

    action_class: ActionClass
    apps: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()

    def covers(self, cls: ActionClass, app: str | None, host: str | None) -> bool:
        """True when this entry preapproves ``cls`` in this app or on this host. A scoped
        entry needs the scope to be known."""
        if cls is not self.action_class:
            return False
        if not self.apps and not self.domains:
            return True
        if app and any(app.casefold() == a.casefold() for a in self.apps):
            return True
        return bool(host) and domain_allowed(host or "", self.domains)


@dataclass(frozen=True, slots=True)
class PolicyBudgets:
    """Run limits. ``None`` means no limit from the policy."""

    max_steps: int | None = 200
    max_minutes: float | None = 20.0
    max_cost_usd: float | None = 2.0


@dataclass(frozen=True, slots=True)
class RiskCheck:
    """The model risk check (A-7.3). ``model`` is a ``provider:model`` reference; empty means
    the ``gate`` role of the config."""

    enabled: bool = True
    model: str = ""
    timeout_s: float = 8.0


@dataclass(frozen=True, slots=True)
class Policy:
    """A validated, immutable C-8 policy."""

    version: int = 1
    mode: str = "interactive"
    allow: AllowRules = AllowRules()
    exclude_apps: tuple[str, ...] = ()
    exclude_windows: tuple[str, ...] = ()
    ask: frozenset[ActionClass] = frozenset(ASK_BY_DEFAULT)
    deny: frozenset[ActionClass] = frozenset(DENY_BY_DEFAULT)
    preapproved: tuple[Preapproval, ...] = ()
    budgets: PolicyBudgets = PolicyBudgets()
    approval_timeout_s: int = 30
    #: Read back the element under the pointer and the focused field before acting (A-7.2).
    probe: bool = True
    risk_check: RiskCheck = RiskCheck()
    source: str = "<built-in>"
    digest: str = field(default="", compare=False)

    def with_mode(self, mode: str) -> Policy:
        """A copy in ``mode``. Only ever tightens: ``ci`` stays ``ci``."""
        if mode not in _MODES:
            raise PolicyError(f"unknown mode {mode!r}")
        if self.mode == "ci" or mode == self.mode:
            return self
        return replace(self, mode=mode)

    def is_excluded(self, app: str) -> bool:
        """True for an app in ``exclude_from_capture``."""
        return app.casefold() in {a.casefold() for a in self.exclude_apps}

    def preapproves(self, cls: ActionClass, app: str | None, host: str | None) -> bool:
        """True when an ``ask`` class is preapproved here. Never true for a denied class."""
        if cls in self.deny or cls in _ALWAYS_DENIED:
            return False
        return any(p.covers(cls, app, host) for p in self.preapproved)

    def hard_rules(self) -> HardRules:
        """The rules sent to the executor in ``ready`` (C-1, C-8)."""
        exclude = None
        if self.exclude_apps or self.exclude_windows:
            exclude = AppWindowList(
                apps=list(self.exclude_apps) or None, windows=list(self.exclude_windows) or None
            )
        allow = AllowList(apps=list(self.allow.apps), domains=list(self.allow.domains))
        return HardRules(exclude_from_capture=exclude, allow=allow)


# --- loading ----------------------------------------------------------------------------------


def policy_path(explicit: str | Path | None = None) -> Path | None:
    """The policy file to use: ``explicit``, else ``ANYDIVE_POLICY``, else None (packaged)."""
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get(POLICY_ENV, "").strip()
    return Path(env).expanduser() if env else None


def load_policy(path: str | Path | None = None, *, mode: str | None = None) -> Policy:
    """Load and validate a policy. ``path`` None means ``ANYDIVE_POLICY`` or the packaged
    default. ``mode`` may tighten the file's mode to ``ci`` (an unattended run), never loosen it.

    Raises :class:`PolicyError` for a missing or invalid file.
    """
    chosen = policy_path(path)
    if chosen is None:
        text = resources.files("anydive.safety").joinpath("default_policy.yaml").read_text("utf-8")
        source = "<packaged default>"
    else:
        try:
            text = chosen.read_text(encoding="utf-8")
        except OSError as exc:
            raise PolicyError(f"cannot read policy {chosen}: {exc.strerror}") from exc
        source = str(chosen)
    policy = parse_policy(_yaml(text, source), source=source)
    return policy.with_mode(mode) if mode else policy


def _yaml(text: str, source: str) -> Mapping[str, Any]:
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyError(f"{source}: not valid YAML ({type(exc).__name__})") from exc
    if not isinstance(data, Mapping):
        raise PolicyError(f"{source}: a policy is a mapping")
    return data


def parse_policy(data: Mapping[str, Any], *, source: str = "<inline>") -> Policy:
    """Validate a decoded policy mapping. Raises :class:`PolicyError` naming the bad field."""
    unknown = set(data) - _TOP_KEYS
    if unknown:
        raise PolicyError(f"{source}: unknown keys {sorted(unknown)}")
    if data.get("version") != 1:
        raise PolicyError(f"{source}: version must be 1")
    mode = data.get("mode", "interactive")
    if mode not in _MODES:
        raise PolicyError(f"{source}: mode must be interactive or ci")
    allow_raw = _mapping(data.get("allow", {}), "allow", source, {"apps", "domains"})
    allow = AllowRules(
        _strings(allow_raw.get("apps", []), "allow.apps", source),
        _strings(allow_raw.get("domains", []), "allow.domains", source),
    )
    excl = _mapping(
        data.get("exclude_from_capture", {}), "exclude_from_capture", source, {"apps", "windows"}
    )
    ask = _classes(data.get("ask", list(ASK_BY_DEFAULT)), "ask", source)
    deny = _classes(data.get("deny", list(DENY_BY_DEFAULT)), "deny", source)
    deny |= _ALWAYS_DENIED
    both = ask & deny
    if both:
        raise PolicyError(f"{source}: classes both in ask and deny: {sorted(both)}")
    pre = tuple(_preapproval(e, source) for e in _list(data.get("preapproved", []), "preapproved"))
    for p in pre:
        if p.action_class in deny:
            raise PolicyError(f"{source}: preapproved class {p.action_class} is denied")
    policy = Policy(
        version=1,
        mode=mode,
        allow=allow,
        exclude_apps=_strings(excl.get("apps", []), "exclude_from_capture.apps", source),
        exclude_windows=_strings(excl.get("windows", []), "exclude_from_capture.windows", source),
        ask=frozenset(ask),
        deny=frozenset(deny),
        preapproved=pre,
        budgets=_budgets(data.get("budgets", {}), source),
        approval_timeout_s=_int(data.get("approval_timeout_s", 30), "approval_timeout_s", 1, 600),
        probe=_bool(data.get("probe", True), "probe", source),
        risk_check=_risk(data.get("risk_check", {}), source),
        source=source,
    )
    digest = hashlib.sha256(json.dumps(_canonical(policy), sort_keys=True).encode()).hexdigest()
    return replace(policy, digest=digest[:16])


def _canonical(p: Policy) -> dict[str, Any]:
    return {
        "mode": p.mode,
        "allow": [sorted(p.allow.apps), sorted(p.allow.domains)],
        "exclude": [sorted(p.exclude_apps), sorted(p.exclude_windows)],
        "ask": sorted(p.ask),
        "deny": sorted(p.deny),
        "pre": [[str(x.action_class), sorted(x.apps), sorted(x.domains)] for x in p.preapproved],
        "budgets": [p.budgets.max_steps, p.budgets.max_minutes, p.budgets.max_cost_usd],
        "timeout": p.approval_timeout_s,
        "probe": p.probe,
        "risk": [p.risk_check.enabled, p.risk_check.model, p.risk_check.timeout_s],
    }


def _mapping(v: Any, name: str, source: str, keys: set[str]) -> Mapping[str, Any]:
    if v is None:
        return {}
    if not isinstance(v, Mapping):
        raise PolicyError(f"{source}: {name} must be a mapping")
    unknown = set(v) - keys
    if unknown:
        raise PolicyError(f"{source}: unknown keys in {name}: {sorted(unknown)}")
    return v


def _list(v: Any, name: str) -> Sequence[Any]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise PolicyError(f"{name} must be a list")
    return v


def _strings(v: Any, name: str, source: str) -> tuple[str, ...]:
    items = _list(v, f"{source}: {name}")
    if not all(isinstance(s, str) and s.strip() for s in items):
        raise PolicyError(f"{source}: {name} must be a list of non-empty strings")
    return tuple(s.strip() for s in items)


def _classes(v: Any, name: str, source: str) -> set[ActionClass]:
    out: set[ActionClass] = set()
    for s in _strings(v, name, source):
        if s == "handoff":
            raise PolicyError(
                f"{source}: handoff in {name}: a hand-off always needs a person (RFC 0005)"
            )
        try:
            out.add(ActionClass(s))
        except ValueError:
            raise PolicyError(f"{source}: unknown action class {s!r} in {name}") from None
    return out


def _preapproval(e: Any, source: str) -> Preapproval:
    if isinstance(e, str):
        e = {"class": e}
    m = _mapping(e, "preapproved entry", source, {"class", "apps", "domains"})
    classes = _classes([m.get("class")], "preapproved", source)
    return Preapproval(
        classes.pop(),
        _strings(m.get("apps", []), "preapproved.apps", source),
        _strings(m.get("domains", []), "preapproved.domains", source),
    )


def _budgets(v: Any, source: str) -> PolicyBudgets:
    m = _mapping(v, "budgets", source, {"max_steps", "max_minutes", "max_cost_usd"})
    d = PolicyBudgets()
    steps = m.get("max_steps", d.max_steps)
    minutes = m.get("max_minutes", d.max_minutes)
    cost = m.get("max_cost_usd", d.max_cost_usd)
    return PolicyBudgets(
        None if steps is None else _int(steps, "budgets.max_steps", 1, 100_000),
        None if minutes is None else _number(minutes, "budgets.max_minutes"),
        None if cost is None else _number(cost, "budgets.max_cost_usd"),
    )


def _risk(v: Any, source: str) -> RiskCheck:
    m = _mapping(v, "risk_check", source, {"enabled", "model", "timeout_s"})
    model = m.get("model") or ""
    if not isinstance(model, str):
        raise PolicyError(f"{source}: risk_check.model must be a string")
    return RiskCheck(
        _bool(m.get("enabled", True), "risk_check.enabled", source),
        model.strip(),
        _number(m.get("timeout_s", 8.0), "risk_check.timeout_s"),
    )


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise PolicyError(f"{name} must be an integer from {lo} to {hi}")
    return v


def _number(v: Any, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or v <= 0:
        raise PolicyError(f"{name} must be a positive number")
    return float(v)


def _bool(v: Any, name: str, source: str) -> bool:
    if not isinstance(v, bool):
        raise PolicyError(f"{source}: {name} must be true or false")
    return v
