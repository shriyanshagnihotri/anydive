"""Start A-1's mock executor (mocks/executor) for A-5 integration tests.

The mock is built once per test session with ``go build``; tests that need it are skipped when
Go is not installed. Each :class:`MockExecutor` serves one FakeScreen script on a free loopback
port (ADR-0005).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import socket
import subprocess
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
MOCK_DIR = REPO / "mocks" / "executor"


def build_mock(out_dir: Path) -> Path:
    """Build the mock executor binary into ``out_dir``; skip the test when Go is missing."""
    go = shutil.which("go")
    if go is None:
        pytest.skip("go is not installed; the mock executor cannot be built")
    binary = out_dir / "mock-executor"
    subprocess.run([go, "build", "-o", str(binary), "."], cwd=MOCK_DIR, check=True)  # noqa: S603
    return binary


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@contextlib.asynccontextmanager
async def mock_executor(
    binary: Path, workdir: Path, script: Mapping[str, Any] | None = None, *args: str
) -> AsyncIterator[str]:
    """Run the mock on a free port and yield its URL."""
    port = free_port()
    argv = [str(binary), "--addr", f"127.0.0.1:{port}", "--quiet", *args]
    if script is not None:
        path = workdir / f"script-{port}.json"
        path.write_text(json.dumps(script), encoding="utf-8")
        argv += ["--script", str(path)]
    proc = await asyncio.create_subprocess_exec(*argv)
    try:
        for _ in range(250):
            try:
                _, w = await asyncio.open_connection("127.0.0.1", port)
                w.close()
                await w.wait_closed()
                break
            except OSError:
                await asyncio.sleep(0.02)
        else:
            raise RuntimeError("mock executor did not start")
        yield f"ws://127.0.0.1:{port}/v0/session"
    finally:
        proc.terminate()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), 2)
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
