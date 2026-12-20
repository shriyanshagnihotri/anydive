"""Local executor lifecycle from the CLI (A-10.3): start, stop, status.

``anydive executor start --target browser`` runs ``anydive-executor`` in the background on a
loopback port and records it in ``$ANYDIVE_HOME/executor/<target>.json`` (pid, address, log).
``anydive run --target browser`` then finds that executor's URL. Status probes the C-1
``hello`` without starting a session (the probe closes before ``ready``).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from anydive.config import DEFAULT_EXECUTOR_URL, Config, Secret
from anydive.loop.client import PROTOCOL_VERSION, ExecutorError, choose_version
from anydive.proto import Envelope, ErrorBody, HelloBody, MessageType

__all__ = [
    "Probe",
    "Started",
    "executor_url_for",
    "probe",
    "read_state",
    "start",
    "stop",
]

DEFAULT_PORTS: Final = {"macos": 7878, "browser": 7879, "fake": 7880}
_START_WAIT_S: Final = 20.0


@dataclass(frozen=True, slots=True)
class Started:
    """A background executor started by the CLI."""

    target: str
    pid: int
    addr: str
    log: str
    binary: str
    started_at: float

    @property
    def url(self) -> str:
        """Its C-1 session URL."""
        return f"ws://{self.addr}/v0/session"


@dataclass(frozen=True, slots=True)
class Probe:
    """What an executor said in ``hello``, or why it could not be reached."""

    url: str
    reachable: bool
    busy: bool = False
    target: str | None = None
    executor_version: str | None = None
    protocol_versions: tuple[str, ...] = ()
    protocol_ok: bool = False
    overlay: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Plain data."""
        return asdict(self)


def _state_dir(cfg: Config) -> Path:
    return cfg.home / "executor"


def _state_file(cfg: Config, target: str) -> Path:
    return _state_dir(cfg) / f"{target}.json"


def _alive(pid: int) -> bool:
    with contextlib.suppress(ChildProcessError, OSError):
        if os.waitpid(pid, os.WNOHANG)[0] == pid:  # our own child that has exited
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_state(cfg: Config, target: str) -> Started | None:
    """The recorded executor for ``target`` if its process is still alive."""
    path = _state_file(cfg, target)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        started = Started(**data)
    except (OSError, ValueError, TypeError):
        return None
    if not _alive(started.pid):
        with contextlib.suppress(OSError):
            path.unlink()
        return None
    return started


def executor_url_for(cfg: Config, target: str, explicit: str | None = None) -> str:
    """URL to use: ``explicit``, then ``ANYDIVE_EXECUTOR_URL``, then an executor this CLI
    started for ``target``, then the configured URL. When nothing set a URL, the fallback is
    the target's default port (the one ``executor start`` uses), not the macOS port."""
    if explicit:
        return explicit
    if os.environ.get("ANYDIVE_EXECUTOR_URL"):
        return cfg.executor_url
    started = read_state(cfg, target)
    if started is not None:
        return started.url
    if cfg.executor_url == DEFAULT_EXECUTOR_URL and target in DEFAULT_PORTS:
        return f"ws://127.0.0.1:{DEFAULT_PORTS[target]}/v0/session"
    return cfg.executor_url


async def probe(url: str, token: Secret | None = None, timeout_s: float = 3.0) -> Probe:
    """Read the executor's ``hello`` (or its ``session_busy`` refusal) and close."""
    headers = {"Authorization": f"Bearer {token.reveal()}"} if token else None
    try:
        async with connect(url, additional_headers=headers, open_timeout=timeout_s) as ws:
            raw = await asyncio.wait_for(ws.recv(), timeout_s)
    except (OSError, InvalidHandshake, TimeoutError, ConnectionClosed) as exc:
        return Probe(url, reachable=False, error=str(exc) or type(exc).__name__)
    try:
        env = Envelope.model_validate_json(raw)
    except ValueError as exc:
        return Probe(url, reachable=True, error=f"not a C-1 executor: {exc}")
    if env.type is MessageType.ERROR:
        body = ErrorBody.model_validate(env.body)
        busy = str(body.code) == "session_busy"
        return Probe(url, reachable=True, busy=busy, error=f"{body.code}: {body.detail}")
    if env.type is not MessageType.HELLO:
        return Probe(url, reachable=True, error=f"expected hello, got {env.type}")
    hello = HelloBody.model_validate(env.body)
    try:
        choose_version(hello.protocol_versions)
        ok = True
    except ExecutorError:
        ok = False
    return Probe(
        url,
        reachable=True,
        target=hello.target,
        executor_version=hello.executor_version,
        protocol_versions=tuple(hello.protocol_versions),
        protocol_ok=ok,
        overlay=hello.capabilities.overlay,
        error=None
        if ok
        else f"executor speaks {hello.protocol_versions}, brain {PROTOCOL_VERSION}",
    )


def start(
    cfg: Config,
    target: str,
    binary: Path,
    *,
    port: int | None = None,
    target_opts: dict[str, str] | None = None,
    wait_s: float = _START_WAIT_S,
) -> Started:
    """Start ``anydive-executor --target <target>`` in the background and wait for it."""
    existing = read_state(cfg, target)
    if existing is not None:
        raise RuntimeError(
            f"a {target} executor is already running (pid {existing.pid}, {existing.url}); "
            f"stop it with: anydive executor stop --target {target}"
        )
    addr = f"127.0.0.1:{port or DEFAULT_PORTS.get(target, 7878)}"
    state_dir = _state_dir(cfg)
    state_dir.mkdir(parents=True, exist_ok=True)
    log_path = state_dir / f"{target}.log"
    argv = [str(binary), "--target", target, "--addr", addr]
    for key, value in sorted((target_opts or {}).items()):
        argv += ["--target-opt", f"{key}={value}"]
    with log_path.open("ab") as log:
        proc = subprocess.Popen(  # noqa: S603 - our own binary, argv list
            argv,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    started = Started(target, proc.pid, addr, str(log_path), str(binary), time.time())
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"the executor exited with code {proc.returncode}; see {log_path}")
        result = asyncio.run(probe(started.url, cfg.executor_token, timeout_s=1.0))
        if result.reachable:
            _state_file(cfg, target).write_text(json.dumps(asdict(started)), encoding="utf-8")
            return started
        time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"the executor did not answer within {wait_s:.0f} s; see {log_path}")


def stop(cfg: Config, target: str, wait_s: float = 5.0) -> Started | None:
    """Stop the executor started for ``target`` (SIGTERM, then SIGKILL). None if none runs."""
    started = read_state(cfg, target)
    if started is None:
        return None
    os.kill(started.pid, signal.SIGTERM)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and _alive(started.pid):
        time.sleep(0.1)
    if _alive(started.pid):
        os.kill(started.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        _state_file(cfg, target).unlink()
    return started
