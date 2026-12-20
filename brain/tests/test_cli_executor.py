"""Executor lifecycle (A-10.3) with the real executor's fake target, and the hello probe."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from a5_mock_executor import free_port
from a8_executor import build_executor, real_executor

from anydive.cli import codes, main
from anydive.cli import executor as lifecycle
from anydive.config import load_config


@pytest.fixture(scope="module")
def executor_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_executor(tmp_path_factory.mktemp("a10-executor"))


async def test_probe_reads_hello_and_busy(executor_bin: Path) -> None:
    async with real_executor(executor_bin, "--target", "fake") as url:
        found = await lifecycle.probe(url)
        assert found.reachable and found.protocol_ok and found.target == "fake"
        from anydive.loop.client import ExecutorClient
        from anydive.proto import CaptureOptions, ImageFormat

        client = ExecutorClient(
            url, CaptureOptions(max_fps=4, max_width=640, format=ImageFormat.PNG)
        )
        await client.connect()
        try:
            busy = await lifecycle.probe(url)
            assert busy.reachable and busy.busy
        finally:
            await client.close()
    gone = await lifecycle.probe(f"ws://127.0.0.1:{free_port()}/v0/session", timeout_s=0.5)
    assert not gone.reachable


def test_start_status_stop(
    executor_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.delenv("ANYDIVE_EXECUTOR_URL", raising=False)
    port = free_port()
    argv = [
        "executor",
        "start",
        "--target",
        "fake",
        "--port",
        str(port),
        "--executor-bin",
        str(executor_bin),
    ]
    assert main(argv) == codes.OK
    assert f"ws://127.0.0.1:{port}/v0/session" in capsys.readouterr().out
    cfg = load_config()
    assert lifecycle.executor_url_for(cfg, "fake") == f"ws://127.0.0.1:{port}/v0/session"
    assert lifecycle.executor_url_for(cfg, "fake", "ws://x/v0/session") == "ws://x/v0/session"
    assert main(argv) == codes.EXECUTOR  # already running
    assert "already running" in capsys.readouterr().err
    assert main(["executor", "status", "--target", "fake"]) == codes.OK
    assert "running at" in capsys.readouterr().out
    assert main(["executor", "stop", "--target", "fake"]) == codes.OK
    assert "stopped fake executor" in capsys.readouterr().out
    assert lifecycle.read_state(cfg, "fake") is None
    assert main(["executor", "stop", "--target", "fake"]) == codes.OK
    assert "no fake executor" in capsys.readouterr().out


def test_status_without_executor_and_missing_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setenv("ANYDIVE_EXECUTOR_URL", f"ws://127.0.0.1:{free_port()}/v0/session")
    assert main(["executor", "status", "--target", "browser", "--json"]) == codes.EXECUTOR
    assert '"reachable": false' in capsys.readouterr().out
    monkeypatch.setattr("anydive.cli.commands.find_binary", lambda name, explicit=None: None)
    assert main(["executor", "start", "--target", "browser"]) == codes.USAGE


def test_start_reports_an_executor_that_exits(executor_bin: Path, tmp_path: Path) -> None:
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    with pytest.raises(RuntimeError, match="exited"):
        lifecycle.start(cfg, "no-such-target", executor_bin, port=free_port(), wait_s=10)
    assert lifecycle.read_state(cfg, "no-such-target") is None
    assert asyncio.run(lifecycle.probe("ws://127.0.0.1:1/v0/session", timeout_s=0.2)).error


def test_url_falls_back_to_the_targets_default_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no executor started and no URL configured, the browser target looks on 7879,
    where ``executor start --target browser`` puts it, not on the macOS port (G-2 clean install)."""
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.delenv("ANYDIVE_EXECUTOR_URL", raising=False)
    cfg = load_config()
    assert lifecycle.executor_url_for(cfg, "browser") == "ws://127.0.0.1:7879/v0/session"
    assert lifecycle.executor_url_for(cfg, "macos") == "ws://127.0.0.1:7878/v0/session"
    monkeypatch.setenv("ANYDIVE_EXECUTOR_URL", "ws://127.0.0.1:7999/v0/session")
    cfg = load_config()
    assert lifecycle.executor_url_for(cfg, "browser") == "ws://127.0.0.1:7999/v0/session"
