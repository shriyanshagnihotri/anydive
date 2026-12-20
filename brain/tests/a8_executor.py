"""Build and start the real executor (executor/cmd/anydive-executor) for A-8 integration tests.

Tests are skipped when Go is not installed. Each :func:`real_executor` serves one session target
on a free loopback port.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a5_mock_executor import free_port

REPO = Path(__file__).resolve().parents[2]
EXECUTOR_DIR = REPO / "executor"


def build_executor(out_dir: Path) -> Path:
    """Build the executor binary into ``out_dir``; skip the test when Go is missing."""
    go = shutil.which("go")
    if go is None:
        pytest.skip("go is not installed; the executor cannot be built")
    binary = out_dir / "anydive-executor"
    subprocess.run(  # noqa: S603
        [go, "build", "-o", str(binary), "./cmd/anydive-executor"], cwd=EXECUTOR_DIR, check=True
    )
    return binary


@contextlib.asynccontextmanager
async def real_executor(binary: Path, *args: str, start_s: float = 15.0) -> AsyncIterator[str]:
    """Run the executor with ``args`` (``--target ...``) on a free port and yield its URL."""
    port = free_port()
    argv = [str(binary), "--addr", f"127.0.0.1:{port}", "--quiet", *args]
    proc = await asyncio.create_subprocess_exec(*argv)
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + start_s
        while True:
            try:
                _, w = await asyncio.open_connection("127.0.0.1", port)
                w.close()
                await w.wait_closed()
                break
            except OSError:
                if proc.returncode is not None or loop.time() > deadline:
                    raise RuntimeError("executor did not start") from None
                await asyncio.sleep(0.05)
        yield f"ws://127.0.0.1:{port}/v0/session"
    finally:
        if proc.returncode is None:
            proc.terminate()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), 5)
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
