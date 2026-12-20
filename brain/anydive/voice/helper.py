"""The voice helper process, ``anydive-shim --voice`` (ADR-0014).

It speaks newline-delimited JSON on stdin and stdout. This module finds the binary, starts it
and turns its lines into dicts. Audio never reaches this process; only text does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, Protocol

__all__ = ["HelperLink", "SubprocessHelper", "VoiceHelperError", "find_helper"]

log = logging.getLogger(__name__)

#: Repository root when running from a source checkout (brain/anydive/voice/helper.py).
_REPO = Path(__file__).resolve().parents[3]


class VoiceHelperError(RuntimeError):
    """The voice helper could not be found or started."""


class HelperLink(Protocol):
    """A connection to a voice helper: messages in, commands out."""

    def messages(self) -> AsyncIterator[dict[str, Any]]:
        """Each message from the helper, until it exits."""
        ...

    async def send(self, command: dict[str, Any]) -> None:
        """Sends one command. Never raises when the helper is gone."""
        ...

    async def close(self) -> None:
        """Stops the helper (and with it the microphone)."""
        ...


def find_helper(explicit: str | None = None) -> Path:
    """Finds ``anydive-shim`` the way the executor does (docs/targets/macos.md)."""
    candidates: list[Path] = []
    for value in (explicit, os.environ.get("ANYDIVE_SHIM")):
        if value:
            candidates.append(Path(value).expanduser())
    candidates += [
        _REPO / "bin" / "anydive-shim",
        _REPO / "shims" / "macos" / ".build" / "release" / "anydive-shim",
        _REPO / "shims" / "macos" / ".build" / "debug" / "anydive-shim",
    ]
    on_path = shutil.which("anydive-shim")
    if on_path:
        candidates.append(Path(on_path))
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    raise VoiceHelperError(
        "anydive-shim not found: run `make build` (or `cd shims/macos && swift build`), "
        "or set ANYDIVE_SHIM"
    )


def helper_args(
    *,
    hotkey: str | None = None,
    hands_free: bool = False,
    locale: str | None = None,
    input_file: Path | None = None,
    summon_key: str | None = None,
) -> list[str]:
    """Command-line arguments for ``anydive-shim --voice``."""
    args = ["--voice"]
    if hotkey:
        args += ["--hotkey", hotkey]
    if hands_free:
        args.append("--hands-free")
    if locale:
        args += ["--locale", locale]
    if input_file is not None:
        args += ["--input-file", str(input_file)]
    if summon_key:
        args += ["--summon-key", summon_key]
    return args


def parse_line(line: bytes) -> dict[str, Any] | None:
    """One helper message, or None for anything that is not a JSON object with an event."""
    try:
        value = json.loads(line)
    except ValueError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("event"), str):
        return None
    return value


class SubprocessHelper:
    """Runs the voice helper as a child process. It exits when our stdin to it closes."""

    def __init__(self, binary: Path, args: Sequence[str]) -> None:
        self._binary = binary
        self._args = list(args)
        self._proc: asyncio.subprocess.Process | None = None

    async def start(self) -> None:
        """Starts the helper process."""
        try:
            self._proc = await asyncio.create_subprocess_exec(
                str(self._binary),
                *self._args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise VoiceHelperError(f"cannot start {self._binary}: {exc}") from exc

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        proc = self._require()
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                return
            message = parse_line(line)
            if message is None:
                log.debug("voice helper: ignored line %r", line[:200])
                continue
            yield message

    async def send(self, command: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            return
        with contextlib.suppress(ConnectionError, RuntimeError):
            proc.stdin.write(json.dumps(command).encode() + b"\n")
            await proc.stdin.drain()

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.returncode is None:
            with contextlib.suppress(ConnectionError, RuntimeError):
                assert proc.stdin is not None
                proc.stdin.write(b'{"cmd":"quit"}\n')
                await proc.stdin.drain()
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    def _require(self) -> asyncio.subprocess.Process:
        if self._proc is None:
            raise VoiceHelperError("voice helper not started")
        return self._proc
