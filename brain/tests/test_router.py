"""A-6.3 RuleRouter: capability filter, fall back after failure, Anthropic-key-only config."""

from __future__ import annotations

from pathlib import Path

import pytest

from anydive.config import ROLES, load_config
from anydive.interfaces import StepContext
from anydive.proto import ResultBody, ResultErrorCode, ResultStatus
from anydive.providers.registry import load_registry
from anydive.router import RuleRouter

REG = load_registry(Path("/nonexistent"))
QWEN = "openrouter:qwen/qwen4-35b-a3b"
DEEPSEEK = "openrouter:deepseek/deepseek-v4.1-flash-1214"
JEV = "openrouter:typesafe/jev-1.16"


def result(status: ResultStatus) -> ResultBody:
    code = None if status is ResultStatus.SUCCEEDED else ResultErrorCode.SUPERSEDED
    return ResultBody(id="c1", status=status, error_code=code, held_modifiers=[])


def step(role: str = "planner", *results: ResultBody, **hints: str) -> StepContext:
    return StepContext(role, step=3, revision=1, last_results=results, hints=hints)


def router(**models: str) -> RuleRouter:
    return RuleRouter({"planner": DEEPSEEK, **models}, REG)


def test_planner_by_default_and_easy_only_when_asked() -> None:
    r = router(easy=QWEN)
    assert r.choose(step()).ref == DEEPSEEK
    easy = r.choose(step(kind="easy"))
    assert (easy.role, easy.ref) == ("easy", QWEN)
    assert r.choose(step(budget_left_usd="0.01")).ref == QWEN
    assert r.choose(step(budget_left_usd="2")).ref == DEEPSEEK
    assert r.choose(step(budget_left_usd="lots")).ref == DEEPSEEK


@pytest.mark.parametrize("status", [ResultStatus.FAILED, ResultStatus.REJECTED])
def test_falls_back_to_the_planner_after_a_failure(status: ResultStatus) -> None:
    r = router(easy=QWEN)
    ok = result(ResultStatus.SUCCEEDED)
    assert r.choose(step("planner", ok, result(status), kind="easy")).ref == DEEPSEEK
    assert r.choose(step(kind="easy", retries="1")).ref == DEEPSEEK
    assert r.choose(step("planner", ok, kind="easy")).ref == QWEN


def test_never_picks_a_model_missing_a_capability() -> None:
    # Jev has no tool calls: never a planner, even for an easy step.
    assert router(easy=JEV).choose(step(kind="easy")).ref == DEEPSEEK
    # Unknown or disabled models are not chosen for another role.
    assert router(easy="openrouter:acme/unknown").choose(step(kind="easy")).ref == DEEPSEEK
    assert router(easy="openrouter:qwen/qwen3.8-27b").choose(step(kind="easy")).ref == DEEPSEEK
    # A judge needs images: Jev qualifies; a configured judge without them falls back.
    assert router(judge=JEV).choose(step("judge")).ref == JEV
    assert router(judge="openrouter:acme/unknown").choose(step("judge")).ref == DEEPSEEK


def test_easy_model_must_share_the_planner_provider() -> None:
    r = router(easy="anthropic:claude-haiku-5-5")
    assert r.choose(step(kind="easy")).ref == DEEPSEEK


def test_easy_on_another_provider_only_with_a_routed_planner() -> None:
    models = {"planner": "anthropic:claude-sonnet-5-5", "easy": QWEN}
    assert RuleRouter(models, REG).choose(step(kind="easy")).role == "planner"
    routed = RuleRouter(models, REG, easy_any_provider=True)
    assert routed.choose(step(kind="easy")).ref == QWEN
    assert routed.choose(step()).ref == "anthropic:claude-sonnet-5-5"
    failed = result(ResultStatus.FAILED)
    assert routed.choose(step("planner", failed, kind="easy")).role == "planner"


def test_unknown_planner_is_still_used_and_unknown_roles_fall_back() -> None:
    r = RuleRouter({"planner": "openrouter:acme/new-model"}, REG)
    assert r.choose(step()).ref == "openrouter:acme/new-model"
    assert r.choose(step("judge")).ref == "openrouter:acme/new-model"
    assert RuleRouter({"planner": JEV}, REG).choose(step("judge")).ref == JEV
    with pytest.raises(ValueError):
        RuleRouter({"easy": QWEN}, REG)


def test_with_only_an_anthropic_key_every_role_resolves(tmp_path: Path) -> None:
    cfg = load_config({"ANTHROPIC_API_KEY": "sk-a", "ANYDIVE_HOME": str(tmp_path)})
    r = RuleRouter({role: str(ref) for role, ref in cfg.models.items()}, REG)
    for role in ROLES:
        choice = r.choose(step(role, kind="easy"))
        assert choice.provider == "anthropic"
    assert r.choose(step(kind="easy")).ref == "anthropic:claude-haiku-5-5"
