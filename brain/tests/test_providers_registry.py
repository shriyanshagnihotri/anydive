"""Model registry, doctor, the Decisions client and ``make_provider`` (A-6.5, A-6.6). No network."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from anydive.config import ConfigError, ModelRef, Secret, load_config
from anydive.planner.anthropic import AnthropicProvider
from anydive.providers import (
    BadRequest,
    Capability,
    DecisionsClient,
    OpenRouterProvider,
    RateLimited,
    RetryPolicy,
    doctor,
    load_registry,
    make_provider,
)
from anydive.providers.decisions import Question, image_part

FIXTURES = Path(__file__).parent / "fixtures" / "a6"
JEV = "openrouter:typesafe/jev-1.16"


def test_builtin_registry_has_the_bench_models_with_flags() -> None:
    reg = load_registry()
    sonnet = reg.require("anthropic:claude-sonnet-5-5")
    assert sonnet.has({Capability.IMAGE, Capability.TOOL_CALLS, Capability.NATIVE_COMPUTER})
    qwen = reg.require("openrouter:qwen/qwen4-35b-a3b")
    assert qwen.has({Capability.IMAGE, Capability.TOOL_CALLS}) and not qwen.native_computer
    assert qwen.request["provider"] == {"sort": "latency"}
    jev = reg.require(JEV)
    assert jev.api == "decisions" and Capability.DECISIONS in jev.capabilities
    assert not jev.tool_calls
    assert reg.find_model("deepseek/deepseek-v4.1-flash-1214") is not None


def test_openai_entry_is_disabled_by_default() -> None:
    entry = load_registry().require("openai:gpt-5.5")
    assert entry.enabled is False
    usable = load_registry().usable({Capability.TOOL_CALLS}, ["openai"])
    assert usable == []


def test_home_file_overrides_and_extends(tmp_path: Path) -> None:
    (tmp_path / "models.toml").write_text(
        '[[model]]\nref = "openai:gpt-5.5"\nfamily = "openai"\nenabled = true\nimage = true\n'
        'tool_calls = true\n\n[[model]]\nref = "openrouter:acme/vision-1"\nimage = true\n'
    )
    reg = load_registry(tmp_path)
    assert reg.require("openai:gpt-5.5").enabled
    assert reg.require("openrouter:acme/vision-1").family == "openrouter"


@pytest.mark.parametrize(
    "body, message",
    [
        ('[[model]]\nref = "nope"\n', "provider:model"),
        ('[[model]]\nref = "openrouter:a/b"\ncoords = "inches"\n', "coords"),
        ('[[model]]\nref = "openrouter:a/b"\nimage = "yes"\n', "true or false"),
        ('[[model]]\nref = "openrouter:a/b"\nprice_in = -1\n', "non-negative"),
        ('[[model]]\nref = "openrouter:a/b"\nrequest = { model = "x" }\n', "must not set"),
    ],
)
def test_bad_registry_entries_are_rejected(tmp_path: Path, body: str, message: str) -> None:
    (tmp_path / "models.toml").write_text(body)
    with pytest.raises(ConfigError, match=message):
        load_registry(tmp_path)


def test_cost_uses_cached_price() -> None:
    sonnet = load_registry().require("anthropic:claude-sonnet-5-5")
    assert sonnet.cost_usd(1_000_000, 1_000_000, 0) == pytest.approx(0.10)
    assert sonnet.cost_usd(0, 0, 1_000_000) == pytest.approx(10.0)


def _cfg(tmp_path: Path, models: str, **keys: str) -> object:
    (tmp_path / "anydive.toml").write_text(models)
    return load_config({"ANYDIVE_HOME": str(tmp_path), **keys})


def test_doctor_with_only_anthropic_key_resolves_every_role(tmp_path: Path) -> None:
    cfg = load_config({"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "x"})
    checks = doctor(cfg, load_registry())
    roles = [c for c in checks if c.name.startswith("role ")]
    assert len(roles) == 4 and all(c.ok for c in roles)
    assert any(c.name == "judge family" and c.ok is None for c in checks)


def test_doctor_flags_missing_capability_and_wrong_family(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text(f'[models]\nplanner = "{JEV}"\njudge = "{JEV}"\n')
    cfg = load_config(
        {
            "ANYDIVE_HOME": str(tmp_path),
            "ANTHROPIC_API_KEY": "x",
            "OPENROUTER_API_KEY": "sk-secret-y",
        }
    )
    checks = {c.name: c for c in doctor(cfg, load_registry())}
    assert checks["role planner"].ok is False and "tool_calls" in checks["role planner"].detail
    assert checks["role judge"].ok is True
    assert "sk-secret" not in "".join(c.detail for c in checks.values())


def test_make_provider_picks_the_adapter(tmp_path: Path) -> None:
    cfg = load_config(
        {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "x", "OPENROUTER_API_KEY": "y"}
    )
    assert isinstance(make_provider("anthropic:claude-sonnet-5-5", cfg), AnthropicProvider)
    assert isinstance(make_provider("openrouter:qwen/qwen4-35b-a3b", cfg), OpenRouterProvider)
    with pytest.raises(ConfigError, match="decisions"):
        make_provider(JEV, cfg)
    with pytest.raises(ConfigError, match="openai"):
        make_provider(ModelRef("openai", "gpt-5.5"), cfg)


async def test_decisions_client_parses_answers_and_cost() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, content=(FIXTURES / "decisions_judge.json").read_bytes())

    client = DecisionsClient(
        Secret("k"), client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    )
    result = await client.decide(
        "typesafe/jev-1.16",
        ["state", image_part("QUJD")],
        {"ok": Question("noul", "confirmed?"), "btn": Question("box", "the Submit button")},
    )
    assert seen[0]["questions"] == {
        "ok": {"type": "noul", "instructions": "confirmed?"},
        "btn": {"type": "box", "instructions": "the Submit button"},
    }
    assert result.answers["ok"].noul == pytest.approx(0.99)
    box = result.answers["btn"].box
    assert box is not None and box.valid
    assert box.center_px(1280, 720) == (365, 439)
    assert result.cost_usd is not None and result.cost_usd > 0


async def test_decisions_client_errors_are_typed() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            429, json={"error": {"message": "busy"}}, headers={"retry-after": "0"}
        )

    client = DecisionsClient(
        Secret("k"),
        client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        retry=RetryPolicy(attempts=2, base_s=0, max_s=0),
    )
    with pytest.raises(RateLimited):
        await client.decide("m", ["s"], {"q": Question("noul", "x")})

    def missing(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"answers": {}})

    client = DecisionsClient(
        Secret("k"), client=httpx2.AsyncClient(transport=httpx2.MockTransport(missing))
    )
    with pytest.raises(BadRequest, match="lacks"):
        await client.decide("m", ["s"], {"q": Question("noul", "x")})
