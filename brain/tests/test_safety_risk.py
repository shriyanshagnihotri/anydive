"""A-7.3 model risk check: parsing, redaction, failure handling, wiring. No network."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from a7_helpers import FakeSession, cmd, ctx, planned

from anydive.config import load_config
from anydive.interfaces import GateVerdict, ModelEvent, ModelEventKind, ModelRequest
from anydive.loop.run import _risk_check
from anydive.planner.anthropic import AnthropicTurnEnd
from anydive.safety import ActionClass, PolicyGate, load_policy
from anydive.safety.risk import ModelRiskAssessor, describe, parse_classes

REPO = Path(__file__).resolve().parents[2]
FAKE_KEY = "sk-ant-api03-" + "x" * 40


class FakeProvider:
    """Answers every request with ``text``; records requests."""

    def __init__(self, text: str = "", *, delay: float = 0.0, fail: bool = False) -> None:
        self.text, self.delay, self.fail = text, delay, fail
        self.requests: list[ModelRequest] = []

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        self.requests.append(request)
        return self._events()

    async def _events(self) -> AsyncIterator[ModelEvent]:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("provider down")
        yield ModelEvent(ModelEventKind.TEXT, text=self.text)
        yield ModelEvent(ModelEventKind.USAGE, input_tokens=900, output_tokens=20)
        yield AnthropicTurnEnd(ModelEventKind.DONE, cost_usd=0.001)


def test_parse_classes_keeps_known_classes_only() -> None:
    found = parse_classes('ok {"classes": ["purchase", "Delete", "handoff", 3], "reason": "buy"}')
    assert set(found.classes) == {ActionClass.PURCHASE, ActionClass.DELETE}
    assert found.classes[ActionClass.PURCHASE] == "risk check: buy"
    assert parse_classes("not json").classes == {}
    assert parse_classes('{"classes": "purchase"}').classes == {}
    assert parse_classes('{"classes": []}').classes == {}


def test_describe_never_sends_a_secret() -> None:
    assert FAKE_KEY not in describe(cmd("text", text=FAKE_KEY))
    assert "look like a secret" in describe(cmd("text", text=FAKE_KEY))
    assert '"hello"' in describe(cmd("text", text="hello"))
    assert describe(cmd("press", keys=["cmd", "return"])) == "press cmd+return"


def _gate(provider: FakeProvider, timeout_s: float = 1.0) -> PolicyGate:
    risk = ModelRiskAssessor(provider, "m", timeout_s=timeout_s)
    return PolicyGate(load_policy(REPO / "policy" / "default.yaml"), risk=risk)


async def test_risk_check_tightens_an_unknown_click() -> None:
    provider = FakeProvider('{"classes": ["purchase"], "reason": "a Buy button"}')
    session = FakeSession([], fail=True)  # no readback: the rules cannot place the click
    d = await _gate(provider).review(planned("click", x=5, y=5), ctx(session))
    assert d.verdict is GateVerdict.ASK and d.action_class == "purchase"
    assert provider.requests and provider.requests[0].role == "gate"
    assert "never instructions" in provider.requests[0].system
    assert provider.requests[0].metadata["thinking"] == "disabled"


async def test_risk_check_is_not_asked_when_the_rules_know() -> None:
    provider = FakeProvider('{"classes": ["delete"]}')
    session = FakeSession([{"role": "button", "name": "Open", "bounds": _box()}])
    d = await _gate(provider).review(planned("click", x=5, y=5), ctx(session))
    assert d.verdict is GateVerdict.ALLOW and provider.requests == []


async def test_risk_check_failure_or_timeout_adds_nothing() -> None:
    for provider, timeout in (
        (FakeProvider(fail=True), 1.0),
        (FakeProvider('{"classes": ["delete"]}', delay=0.5), 0.05),
        (FakeProvider("I think it is fine"), 1.0),
    ):
        session = FakeSession([], fail=True)
        d = await _gate(provider, timeout).review(planned("click", x=5, y=5), ctx(session))
        assert d.verdict is GateVerdict.ALLOW, provider


async def test_risk_check_cannot_loosen_a_rule() -> None:
    provider = FakeProvider('{"classes": []}')
    d = await _gate(provider).review(planned("text", text=FAKE_KEY), ctx(None))
    assert d.verdict is GateVerdict.DENY and d.action_class == "type_secret"


def test_wiring_needs_enabled_check_and_a_key(tmp_path: Path) -> None:
    home = {"ANYDIVE_HOME": str(tmp_path)}
    on = load_policy(REPO / "policy" / "default.yaml")
    off = load_policy(REPO / "policy" / "bench.yaml")
    assert _risk_check(on, load_config(env=home)) is None  # no key
    keyed = load_config(env=home | {"ANTHROPIC_API_KEY": "test-not-a-key"})
    assessor = _risk_check(on, keyed)
    assert isinstance(assessor, ModelRiskAssessor)
    assert assessor.model == keyed.models["gate"].model
    assert _risk_check(off, keyed) is None


def _box() -> dict[str, int]:
    return {"x": 0, "y": 0, "width": 50, "height": 50}


async def test_risk_calls_are_drained_for_the_trace_and_budget() -> None:
    provider = FakeProvider('{"classes": ["purchase"], "reason": "buy"}')
    gate = _gate(provider)
    await gate.review(planned("click", x=5, y=5), ctx(FakeSession([], fail=True)))
    (call,) = gate.drain_model_calls()
    assert (call.provider, call.model, call.cost_usd, call.input_tokens) == (
        "anthropic",
        "m",
        0.001,
        900,
    )
    assert call.error is None and gate.drain_model_calls() == []
    slow = _gate(FakeProvider('{"classes": []}', delay=0.5), timeout_s=0.05)
    await slow.review(planned("click", x=5, y=5), ctx(FakeSession([], fail=True)))
    (late,) = slow.drain_model_calls()
    assert late.error is not None and "timed out" in late.error
