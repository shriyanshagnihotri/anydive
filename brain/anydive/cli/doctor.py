"""``anydive doctor`` (A-10.2): is this machine ready to run a task?

Checks, in order: configuration, API keys (names only, never values), model roles against the
registry (capabilities), the executor binary, a running executor (reachable, protocol version,
target), macOS permissions through ``anydive-shim --permissions``, a Chromium for the browser
target, and a writable ``ANYDIVE_HOME``. No model is called.

Each check is ``ok``, ``warn`` or ``fail``. With ``--target``, the checks that target needs
fail instead of warning. The command exits 1 when any check fails.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from anydive.cli.executor import Probe, executor_url_for, probe
from anydive.cli.paths import find_binary
from anydive.config import Config, ConfigError, load_config
from anydive.loop.client import PROTOCOL_VERSION
from anydive.providers.registry import doctor as registry_doctor
from anydive.providers.registry import load_registry

__all__ = ["Check", "Status", "run_checks"]

#: Where Chromium-family browsers usually live; chromedp searches the same places.
CHROME_PATHS: Final = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
)
CHROME_NAMES: Final = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
#: Permissions the macOS target needs (shim --permissions keys).
MAC_NEEDS: Final = ("accessibility", "screen_recording")


class Status(StrEnum):
    """Result of one check."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class Check:
    """One doctor line."""

    name: str
    status: Status
    detail: str
    hint: str = ""

    def as_dict(self) -> dict[str, str]:
        """Plain data."""
        return {"name": self.name, "status": str(self.status), "detail": self.detail} | (
            {"hint": self.hint} if self.hint else {}
        )


Prober = Callable[[str, Config], Probe]
Runner = Callable[[list[str]], str]


def _default_probe(url: str, cfg: Config) -> Probe:
    return asyncio.run(probe(url, cfg.executor_token))


def _default_runner(argv: list[str]) -> str:
    return subprocess.run(  # noqa: S603 - our own binaries, argv list
        argv, capture_output=True, text=True, timeout=10, check=True
    ).stdout


def run_checks(
    *,
    target: str | None = None,
    env: Mapping[str, str] | None = None,
    executor_url: str | None = None,
    prober: Prober = _default_probe,
    runner: Runner = _default_runner,
    system: str | None = None,
) -> list[Check]:
    """Run every check and return them in order. Never raises, never prints a key."""
    system = system or platform.system()
    try:
        cfg = load_config(env)
    except ConfigError as exc:
        return [Check("config", Status.FAIL, str(exc), "fix $ANYDIVE_HOME/anydive.toml")]
    checks = [Check("config", Status.OK, f"ANYDIVE_HOME={cfg.home}")]
    checks += _keys_and_models(cfg)
    checks.append(_home(cfg))
    checks += _executor(cfg, target, executor_url, prober, runner)
    if system == "Darwin":
        checks.append(_permissions(target, runner))
    elif target == "macos":
        checks.append(
            Check("macos permissions", Status.FAIL, f"the macos target needs macOS, not {system}")
        )
    checks.append(_browser(target))
    return checks


def _need(target: str | None, wanted: str) -> Status:
    return Status.FAIL if target == wanted else Status.WARN


def _keys_and_models(cfg: Config) -> list[Check]:
    out: list[Check] = []
    for line in registry_doctor(cfg, load_registry(cfg.home)):
        if line.name.startswith("key "):
            provider = line.name.removeprefix("key ")
            var = {"anthropic": "ANTHROPIC_API_KEY", "openrouter": "OPENROUTER_API_KEY"}.get(
                provider, "OPENAI_API_KEY"
            )
            # Only Anthropic is needed: every role falls back to Claude (C-9).
            if line.ok:
                out.append(Check(f"key {var}", Status.OK, "set"))
            elif provider == "anthropic":
                out.append(Check(f"key {var}", Status.FAIL, "not set", f"export {var}=..."))
            else:
                out.append(Check(f"key {var}", Status.OK, "not set (optional)"))
            continue
        status = Status.OK if line.ok else (Status.FAIL if line.ok is False else Status.WARN)
        out.append(Check(line.name.replace("role ", "model "), status, line.detail))
    return out


def _home(cfg: Config) -> Check:
    try:
        cfg.runs_dir.mkdir(parents=True, exist_ok=True)
        probe_file = cfg.runs_dir / ".doctor"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
    except OSError as exc:
        return Check("traces", Status.FAIL, f"{cfg.runs_dir} is not writable: {exc}")
    return Check("traces", Status.OK, f"runs go to {cfg.runs_dir}")


def _executor(
    cfg: Config, target: str | None, explicit: str | None, prober: Prober, runner: Runner
) -> list[Check]:
    out: list[Check] = []
    binary = find_binary("anydive-executor")
    if binary is None:
        out.append(
            Check(
                "executor binary",
                Status.FAIL if target else Status.WARN,
                "anydive-executor not found",
                "run `make build`, or set ANYDIVE_EXECUTOR_BIN",
            )
        )
    else:
        try:
            version = runner([str(binary), "--version"]).strip()
            out.append(Check("executor binary", Status.OK, f"{binary} ({version})"))
        except (OSError, subprocess.SubprocessError) as exc:
            out.append(Check("executor binary", Status.FAIL, f"{binary} does not run: {exc}"))
    url = executor_url_for(cfg, target or "macos", explicit)
    found = prober(url, cfg)
    hint = f"start one: anydive executor start --target {target or 'browser'}"
    if not found.reachable:
        out.append(Check("executor", _need_any(target), f"not reachable at {url}", hint))
        return out
    if found.busy:
        out.append(Check("executor", Status.WARN, f"{url} is busy with another session"))
        return out
    if not found.protocol_ok:
        out.append(Check("executor version", Status.FAIL, found.error or "version mismatch"))
        return out
    detail = (
        f"{url}: target {found.target}, executor {found.executor_version}, "
        f"protocol {','.join(found.protocol_versions)} (brain {PROTOCOL_VERSION})"
    )
    if target and found.target != target:
        out.append(Check("executor", Status.FAIL, detail, f"this executor runs {found.target}"))
    else:
        out.append(Check("executor", Status.OK, detail))
    return out


def _need_any(target: str | None) -> Status:
    return Status.FAIL if target else Status.WARN


def _permissions(target: str | None, runner: Runner) -> Check:
    status = _need(target, "macos")
    shim = find_binary("anydive-shim")
    if shim is None:
        return Check(
            "macos permissions",
            status,
            "anydive-shim not found",
            "run `make build`, or set ANYDIVE_SHIM",
        )
    try:
        state = json.loads(runner([str(shim), "--permissions"]))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return Check("macos permissions", status, f"could not read permissions: {exc}")
    missing = [name for name in MAC_NEEDS if not state.get(name)]
    shown = ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in sorted(state.items()))
    if missing:
        return Check(
            "macos permissions",
            status,
            shown,
            f"grant {', '.join(missing)}: {shim} --setup (permissions belong to this terminal app)",
        )
    return Check("macos permissions", Status.OK, shown)


#: Variables naming the browser binary; ``executor start --target browser`` passes the first
#: one set to the executor as ``--target-opt chrome=<path>``.
CHROME_VARS = ("ANYDIVE_CHROME", "CHROME")


def chrome_from_env(env: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """``(variable, path)`` of the first browser variable that is set, or None."""
    source = os.environ if env is None else env
    for name in CHROME_VARS:
        value = source.get(name)
        if value:
            return name, value
    return None


def find_chrome() -> str | None:
    """A Chromium-family browser on this machine, or None. A browser variable that is set
    wins; when it names no file, nothing is found (the executor would fail the same way)."""
    named = chrome_from_env()
    if named is not None:
        return named[1] if Path(named[1]).is_file() else None
    for path in CHROME_PATHS:
        if Path(path).is_file():
            return path
    for name in CHROME_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _browser(target: str | None) -> Check:
    chrome = find_chrome()
    named = chrome_from_env()
    if named is not None and chrome is None:
        return Check(
            "browser",
            _need(target, "browser"),
            f"{named[0]} is {named[1]}, which is not a file",
            f"fix or unset {named[0]}",
        )
    if chrome is None:
        return Check(
            "browser",
            _need(target, "browser"),
            "no Chrome or Chromium found",
            "install Chrome, or use the container in docker/executor-browser",
        )
    via = f" (from {named[0]}, passed to the executor)" if named is not None else ""
    return Check("browser", Status.OK, chrome + via)


def render(checks: list[Check], color: bool = False) -> str:
    """Human-readable lines."""
    paint = {"ok": "32", "warn": "33", "fail": "31"}
    lines = []
    width = max((len(c.name) for c in checks), default=10)
    for c in checks:
        tag = f"{c.status!s:<4}"
        if color:
            tag = f"\033[{paint[str(c.status)]}m{tag}\033[0m"
        lines.append(f"{tag}  {c.name:<{width}}  {c.detail}")
        if c.hint and c.status is not Status.OK:
            lines.append(f"      {'':<{width}}  -> {c.hint}")
    return "\n".join(lines)
