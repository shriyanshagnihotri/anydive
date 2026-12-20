"""``anydive doctor`` (A-10.2) with a fake prober and fake binaries: no network, no keys."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from anydive.cli import codes, doctor, main
from anydive.cli.doctor import Status, render, run_checks
from anydive.cli.executor import Probe
from anydive.config import Config

SECRET = "sk-ant-not-a-real-key-0123456789"  # noqa: S105 - a fake key for redaction tests


def hello(url: str, cfg: Config) -> Probe:
    return Probe(
        url,
        True,
        target="browser",
        executor_version="0.0.0-dev",
        protocol_versions=("0.1",),
        protocol_ok=True,
    )


def down(url: str, cfg: Config) -> Probe:
    return Probe(url, False, error="refused")


def shim_ok(argv: list[str]) -> str:
    if argv[-1] == "--permissions":
        return json.dumps(
            {
                "accessibility": True,
                "screen_recording": True,
                "input_monitoring": False,
                "post_events": True,
            }
        )
    return "0.0.0-dev\n"


def shim_missing(argv: list[str]) -> str:
    if argv[-1] == "--permissions":
        return json.dumps({"accessibility": False, "screen_recording": True})
    return "0.0.0-dev\n"


def by_name(checks: list[doctor.Check]) -> dict[str, doctor.Check]:
    return {c.name: c for c in checks}


def env(tmp_path: Path, **extra: str) -> dict[str, str]:
    return {"ANYDIVE_HOME": str(tmp_path), **extra}


@pytest.fixture(autouse=True)
def binaries(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "bin-fake"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(doctor, "find_binary", lambda name, explicit=None: fake)
    monkeypatch.setattr(doctor, "find_chrome", lambda: "/Applications/Chrome")


def test_all_good_for_browser(tmp_path: Path) -> None:
    checks = run_checks(
        target="browser",
        env=env(tmp_path, ANTHROPIC_API_KEY=SECRET),
        prober=hello,
        runner=shim_ok,
        system="Darwin",
    )
    assert all(c.status is not Status.FAIL for c in checks), render(checks)
    names = by_name(checks)
    assert names["key ANTHROPIC_API_KEY"].detail == "set"
    assert names["key OPENROUTER_API_KEY"].status is Status.OK  # optional
    assert "protocol 0.1" in names["executor"].detail
    assert names["macos permissions"].status is Status.OK
    assert SECRET not in render(checks) and SECRET not in json.dumps([c.as_dict() for c in checks])


def test_missing_key_unreachable_executor_and_permissions(tmp_path: Path) -> None:
    checks = by_name(
        run_checks(
            target="macos", env=env(tmp_path), prober=down, runner=shim_missing, system="Darwin"
        )
    )
    assert checks["key ANTHROPIC_API_KEY"].status is Status.FAIL
    assert checks["executor"].status is Status.FAIL
    assert "anydive executor start" in checks["executor"].hint
    assert checks["macos permissions"].status is Status.FAIL
    assert "--setup" in checks["macos permissions"].hint


def test_without_target_executor_is_only_a_warning(tmp_path: Path) -> None:
    checks = by_name(
        run_checks(
            env=env(tmp_path, ANTHROPIC_API_KEY="k"), prober=down, runner=shim_ok, system="Linux"
        )
    )
    assert checks["executor"].status is Status.WARN
    assert "macos permissions" not in checks


def test_wrong_target_and_version_fail(tmp_path: Path) -> None:
    def other(url: str, cfg: Config) -> Probe:
        return Probe(url, True, target="macos", protocol_versions=("0.1",), protocol_ok=True)

    def old(url: str, cfg: Config) -> Probe:
        return Probe(url, True, target="browser", protocol_versions=("9.0",), error="speaks 9.0")

    e = env(tmp_path, ANTHROPIC_API_KEY="k")
    assert (
        by_name(run_checks(target="browser", env=e, prober=other, runner=shim_ok, system="Linux"))[
            "executor"
        ].status
        is Status.FAIL
    )
    assert (
        by_name(run_checks(target="browser", env=e, prober=old, runner=shim_ok, system="Linux"))[
            "executor version"
        ].status
        is Status.FAIL
    )


def test_bad_config_file_fails_first(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text("[models]\napi_key = 'x'\n", encoding="utf-8")
    checks = run_checks(env=env(tmp_path), prober=hello, runner=shim_ok, system="Linux")
    assert [c.name for c in checks] == ["config"] and checks[0].status is Status.FAIL


def test_doctor_command_exit_code_and_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(doctor, "_default_probe", down)
    monkeypatch.setattr(doctor, "_default_runner", shim_ok)
    monkeypatch.setattr(
        "anydive.cli.commands.run_checks",
        lambda **kw: run_checks(prober=down, runner=shim_ok, **kw),
    )
    assert main(["doctor", "--json"]) == codes.FAILED
    data = json.loads(capsys.readouterr().out)
    assert {
        "name": "key ANTHROPIC_API_KEY",
        "status": "fail",
        "detail": "not set",
        "hint": "export ANTHROPIC_API_KEY=...",
    } in data
