"""The Claude planner thinks only on ``[loop] think_targets``; elsewhere it plans with thinking
off, which starts the first action of a turn sooner (offline bench 2026-12-21: first token
1.57 s with adaptive thinking against 0.93 s without, on a Mac frame)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from anydive.config import ConfigError, ModelRef, load_config
from anydive.interfaces.types import ModelEvent, ModelRequest
from anydive.planner.anthropic import META_THINKING, THINKING_OFF
from anydive.planner.select import make_planner


class _Silent:
    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:  # never called
        raise AssertionError


def _env(tmp_path: Path) -> dict[str, str]:
    return {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "sk-ant-test-0000"}


def test_think_targets_default_and_override(tmp_path: Path) -> None:
    env = _env(tmp_path)
    assert load_config(env).loop.think_targets == ("browser",)
    (tmp_path / "anydive.toml").write_text('[loop]\nthink_targets = ["browser", "macos"]\n')
    assert load_config(env).loop.think_targets == ("browser", "macos")
    (tmp_path / "anydive.toml").write_text("[loop]\nthink_targets = []\n")
    assert load_config(env).loop.think_targets == ()
    (tmp_path / "anydive.toml").write_text('[loop]\nthink_targets = "macos"\n')
    with pytest.raises(ConfigError, match="think_targets"):
        load_config(env)


@pytest.mark.parametrize(
    ("targets", "target", "off"),
    [
        ('["browser", "macos"]', "macos", False),
        ('["browser"]', "macos", True),
        ('["browser"]', "browser", False),
    ],
)
def test_claude_planner_thinks_only_on_listed_targets(
    tmp_path: Path, targets: str, target: str, off: bool
) -> None:
    (tmp_path / "anydive.toml").write_text(f"[loop]\nthink_targets = {targets}\n")
    cfg = load_config(_env(tmp_path))
    ref = ModelRef.parse("anthropic:claude-sonnet-5-5")
    planner = make_planner(ref, _Silent(), cfg, target=target)
    meta = planner._metadata
    assert (meta.get(META_THINKING) == THINKING_OFF) is off
