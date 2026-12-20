"""Build and start A-1's mock executor (ADR-0005), one process per run, on a free loopback port."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import socket
import subprocess
import tempfile
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

from anydive_bench.tasks import BENCH_DIR

REPO_DIR = BENCH_DIR.parent
MOCK_SRC = REPO_DIR / "mocks" / "executor"
WS_PATH = "/v0/session"


class ExecutorError(RuntimeError):
    """The mock executor could not be built or started."""


def build_mock_executor(out_dir: Path | None = None) -> Path:
    """``go build`` the mock executor; returns the binary path."""
    go = shutil.which("go")
    if go is None:
        raise ExecutorError("Go is needed to build mocks/executor (or pass --mock-executor)")
    out_dir = out_dir or Path(tempfile.mkdtemp(prefix="anydive-bench-"))
    binary = out_dir / "mock-executor"
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [go, "build", "-o", str(binary), "."],
        cwd=MOCK_SRC,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ExecutorError(f"go build failed: {proc.stderr.strip()}")
    return binary


def free_port() -> int:
    """A loopback port that was free a moment ago."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def wait_for_port(port: int, timeout_s: float = 5.0) -> None:
    """Poll until something listens on the loopback port."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            if asyncio.get_running_loop().time() > deadline:
                raise ExecutorError(f"nothing listening on port {port}") from None
            await asyncio.sleep(0.02)
            continue
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        return


@contextlib.asynccontextmanager
async def mock_executor(
    binary: Path, script: Mapping[str, Any], workdir: Path
) -> AsyncIterator[str]:
    """Start the mock with a FakeScreen script; yields its WebSocket URL; stops it on exit."""
    script_path = workdir / "fake_screen.json"
    script_path.write_text(json.dumps(script), encoding="utf-8")
    last: Exception | None = None
    for _ in range(3):
        port = free_port()
        proc = await asyncio.create_subprocess_exec(
            str(binary),
            "--addr",
            f"127.0.0.1:{port}",
            "--script",
            str(script_path),
            "--quiet",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await wait_for_port(port)
        except ExecutorError as exc:
            last = exc
            proc.kill()
            await proc.wait()
            continue
        try:
            yield f"ws://127.0.0.1:{port}{WS_PATH}"
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
        return
    raise ExecutorError(f"mock executor did not start: {last}")
