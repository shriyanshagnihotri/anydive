"""Tests for the C-9 configuration loader (A-0.4)."""

from pathlib import Path

import pytest

from anydive.config import (
    CLAUDE_FALLBACK,
    DEFAULT_EXECUTOR_URL,
    ConfigError,
    ModelRef,
    Secret,
    load_config,
)

KEY = "sk-ant-test-0000000000000000"


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    return {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": KEY, **extra}


def test_defaults_with_only_anthropic_key(tmp_path: Path) -> None:
    config = load_config(_env(tmp_path))
    assert config.home == tmp_path
    assert config.executor_url == DEFAULT_EXECUTOR_URL
    assert config.record is False
    for role, ref in CLAUDE_FALLBACK.items():
        assert str(config.model_for(role)) == ref


def test_repr_never_reveals_secrets(tmp_path: Path) -> None:
    config = load_config(_env(tmp_path, OPENROUTER_API_KEY="or-secret-1234"))
    text = repr(config) + str(config)
    assert KEY not in text
    assert "or-secret-1234" not in text
    assert config.anthropic_api_key is not None
    assert config.anthropic_api_key.reveal() == KEY


def test_secret_str_and_bool() -> None:
    assert str(Secret("x")) == "***"
    assert not Secret("")


def test_file_models_used_when_provider_key_present(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text(
        '[models]\neasy = "openrouter:qwen/qwen3.8-flash"\n'
        "[capture]\nmax_fps = 2\n[loop]\nkeep_frames = 5\n"
    )
    config = load_config(_env(tmp_path, OPENROUTER_API_KEY="or"))
    assert config.model_for("easy") == ModelRef("openrouter", "qwen/qwen3.8-flash")
    assert config.capture.max_fps == 2
    assert config.loop.keep_frames == 5


def test_roles_fall_back_to_claude_without_provider_key(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text('[models]\njudge = "openrouter:qwen/qwen4-35b-a3b"\n')
    config = load_config(_env(tmp_path))
    assert str(config.model_for("judge")) == CLAUDE_FALLBACK["judge"]


def test_env_overrides_file(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text(
        '[executor]\nurl = "ws://127.0.0.1:9999/v0/session"\n[policy]\npath = "/a.yaml"\n'
    )
    config = load_config(
        _env(
            tmp_path,
            ANYDIVE_EXECUTOR_URL="ws://localhost:7000/v0/session",
            ANYDIVE_POLICY="/b.yaml",
            ANYDIVE_RECORD="1",
        )
    )
    assert config.executor_url == "ws://localhost:7000/v0/session"
    assert config.policy_path == Path("/b.yaml")
    assert config.record is True


@pytest.mark.parametrize("line", ['anthropic_api_key = "x"', '[executor]\ntoken = "x"'])
def test_rejects_secrets_in_file(tmp_path: Path, line: str) -> None:
    (tmp_path / "anydive.toml").write_text(line + "\n")
    with pytest.raises(ConfigError, match="must not contain secrets") as info:
        load_config(_env(tmp_path))
    assert '"x"' not in str(info.value)


@pytest.mark.parametrize(
    ("url", "token", "message"),
    [
        ("ws://10.0.0.5:7878/v0/session", "t", "requires TLS"),
        ("wss://exec.example.test/v0/session", "", "requires ANYDIVE_EXECUTOR_TOKEN"),
        ("http://127.0.0.1:7878", "", "must start with ws"),
    ],
)
def test_remote_executor_rules(tmp_path: Path, url: str, token: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(_env(tmp_path, ANYDIVE_EXECUTOR_URL=url, ANYDIVE_EXECUTOR_TOKEN=token))


def test_remote_executor_ok_with_tls_and_token(tmp_path: Path) -> None:
    config = load_config(
        _env(
            tmp_path,
            ANYDIVE_EXECUTOR_URL="wss://exec.example.test/v0/session",
            ANYDIVE_EXECUTOR_TOKEN="zq-unique-77",  # noqa: S106
        )
    )
    assert config.is_remote_executor()
    assert "zq-unique-77" not in repr(config)


@pytest.mark.parametrize("text", ["claude", ":x", "nope:model", "anthropic:"])
def test_model_ref_rejects_bad_input(text: str) -> None:
    with pytest.raises(ConfigError):
        ModelRef.parse(text)


def test_model_ref_keeps_slashes_and_colons() -> None:
    ref = ModelRef.parse("openrouter:qwen/qwen3.8-flash:free")
    assert ref.model == "qwen/qwen3.8-flash:free"


def test_invalid_numbers_and_toml(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text("[capture]\nmax_fps = 0\n")
    with pytest.raises(ConfigError, match="positive integer"):
        load_config(_env(tmp_path))
    (tmp_path / "anydive.toml").write_text("not = [toml")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(_env(tmp_path))


def test_unknown_role_rejected(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text('[models]\npilot = "anthropic:x"\n')
    with pytest.raises(ConfigError, match="unknown model roles"):
        load_config(_env(tmp_path))
    config = load_config(_env(tmp_path / "other"))
    with pytest.raises(ConfigError, match="unknown model role"):
        config.model_for("pilot")
