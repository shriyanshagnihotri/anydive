"""``anydive`` entry point: every command has --help, exit codes, --env-file (A-10.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from anydive import __version__
from anydive.cli import codes, main
from anydive.cli.paths import load_env_file
from anydive.proto import RunOutcome

COMMANDS = [
    [],
    ["doctor"],
    ["executor"],
    ["run"],
    ["trace"],
    ["trace", "list"],
    ["trace", "show"],
    ["trace", "export"],
    ["mcp"],
    ["mcp", "serve"],
]


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


@pytest.mark.parametrize("argv", COMMANDS, ids=lambda a: " ".join(a) or "anydive")
def test_every_command_has_help(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*argv, "--help"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: anydive")
    assert len(out.splitlines()) > 3


def test_bench_and_voice_pass_help_through(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["bench", "run", "--help"]) == 0
    assert "--suite" in capsys.readouterr().out
    assert main(["voice", "--help"]) == 0
    assert "--hotkey" in capsys.readouterr().out


def test_usage_errors_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == codes.USAGE
    assert main(["nope"]) == codes.USAGE
    assert main(["run", "x", "--target", "windows"]) == codes.USAGE
    capsys.readouterr()


def test_run_rejects_bad_assertion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    assert main(["run", "x", "--assert", "colour:red"]) == codes.USAGE
    assert "KIND" in capsys.readouterr().err


def test_run_without_key_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["run", "do it"]) == codes.USAGE
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err


def test_outcome_exit_codes() -> None:
    assert codes.for_outcome(RunOutcome.SUCCESS) == 0
    assert codes.for_outcome(RunOutcome.FAILURE) == 1
    assert codes.for_outcome(RunOutcome.ERROR) == 3
    assert codes.for_outcome(RunOutcome.IMPOSSIBLE) == 4
    assert codes.for_outcome(RunOutcome.ABORTED) == 5


def test_env_file_loads_names_without_overriding(tmp_path: Path) -> None:
    path = tmp_path / "env"
    path.write_text(
        "# keys\nexport A_KEY='one'\nB_KEY=\"two\"\nC_KEY=three\nnot a line\nB_KEY=again\n",
        encoding="utf-8",
    )
    env = {"C_KEY": "kept"}
    assert load_env_file(path, env) == ["A_KEY", "B_KEY"]
    assert env == {"A_KEY": "one", "B_KEY": "two", "C_KEY": "kept"}
    assert load_env_file(tmp_path / "missing", env) == []
