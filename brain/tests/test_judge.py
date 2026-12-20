"""A-6.4 judges and ``JudgedOracle``: offline, with recorded or scripted answers. No network."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx2
import pytest
from a5_planner_helpers import ScriptedProvider, frame

from anydive.config import Config, ConfigError, ModelRef, Secret
from anydive.interfaces import (
    Assertion,
    CheckResult,
    CheckVerdict,
    Claim,
    Evidence,
    ExecutorSession,
    ModelEvent,
    ModelEventKind,
    Verdict,
)
from anydive.judge import (
    ChatJudge,
    DecisionsJudge,
    claim_text,
    make_judge,
    parse_verdict,
    readback_text,
)
from anydive.loop.run import _default_oracle
from anydive.proto import InspectArgs, InspectKind, ReadbackBody
from anydive.providers.decisions import DecisionsClient
from anydive.verify import JudgedOracle, ReadbackOracle

PASS, FAIL, UNKNOWN = CheckVerdict.PASS, CheckVerdict.FAIL, CheckVerdict.UNKNOWN


def decisions(noul: float | None, status: int = 200) -> tuple[DecisionsClient, list[Any]]:
    seen: list[Any] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        if status != 200:
            return httpx2.Response(status, json={"error": {"message": "nope"}})
        answer = {"type": "noul", "noul": noul}
        body = {
            "model": "typesafe/jev-1.16-20261216",
            "answers": {"holds": answer},
            "usage": {"input_tokens": 1500, "output_tokens": 1, "cost": 3.2e-05},
        }
        return httpx2.Response(200, json=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return DecisionsClient(None, client=client), seen


def readback(text: str) -> ReadbackBody:
    return ReadbackBody(id="rb1", kind=InspectKind.TEXT, payload={"text": text}, truncated=False)


EVIDENCE = Evidence(frames=(frame("f9"),), readbacks=(readback("Order confirmed"),))
CLAIM = Claim("The text 'Order confirmed' is visible on the screen.")


@pytest.mark.parametrize(
    ("noul", "verdict"), [(0.97, PASS), (0.5, UNKNOWN), (0.03, FAIL), (None, UNKNOWN)]
)
async def test_decisions_judge_thresholds(noul: float | None, verdict: CheckVerdict) -> None:
    client, seen = decisions(noul)
    out = await DecisionsJudge(client, "typesafe/jev-1.16").judge(CLAIM, EVIDENCE)
    assert out.verdict is verdict
    body = seen[0]
    assert body["model"] == "typesafe/jev-1.16"
    assert body["questions"]["holds"]["type"] == "noul"
    assert "Order confirmed" in body["questions"]["holds"]["instructions"]
    assert body["state"][-1]["type"] == "image_url"  # the frame, after the readback text
    assert "Order confirmed" in body["state"][0]


async def test_decisions_judge_errors_and_missing_evidence_are_unknown() -> None:
    client, _ = decisions(0.9, status=500)
    out = await DecisionsJudge(client, "m").judge(CLAIM, EVIDENCE)
    assert out.verdict is UNKNOWN and "judge call failed" in out.reason
    client, seen = decisions(0.9)
    out = await DecisionsJudge(client, "m").judge(CLAIM, Evidence())
    assert out.verdict is UNKNOWN and not seen
    with pytest.raises(ValueError):
        DecisionsJudge(client, "m", pass_at=0.2, fail_at=0.5)


@pytest.mark.parametrize(
    ("text", "verdict"),
    [
        ('{"verdict": "pass", "confidence": 0.95, "reason": "shown"}', PASS),
        ('Sure. {"verdict": "fail", "confidence": 0.9}', FAIL),
        ('{"verdict": "pass", "confidence": 0.4}', UNKNOWN),
        ('{"verdict": "maybe", "confidence": 1}', UNKNOWN),
        ("not json", UNKNOWN),
    ],
)
def test_parse_verdict(text: str, verdict: CheckVerdict) -> None:
    assert parse_verdict(text, 0.8).verdict is verdict


async def test_chat_judge_sends_frame_and_readback() -> None:
    answer = '{"verdict": "pass", "confidence": 0.9, "reason": "visible"}'
    provider = ScriptedProvider(
        [ModelEvent(ModelEventKind.TEXT, text=answer), ModelEvent(ModelEventKind.DONE)]
    )
    out = await ChatJudge(provider, "claude-sonnet-5-5").judge(CLAIM, EVIDENCE)
    assert out.verdict is PASS
    (request,) = provider.requests
    assert request.role == "judge"
    kinds = [b["type"] for b in request.messages[0]["content"]]
    assert kinds == ["text", "text", "image"]


async def test_chat_judge_error_event_is_unknown() -> None:
    provider = ScriptedProvider([ModelEvent(ModelEventKind.ERROR, error="overloaded")])
    out = await ChatJudge(provider, "m").judge(CLAIM, EVIDENCE)
    assert out.verdict is UNKNOWN


def test_claim_text_per_kind() -> None:
    assert "'Saved'" in claim_text(Assertion("text_visible", {"text": "Saved"}))
    assert "address bar" in claim_text(Assertion("url_is", {"url": "http://x/a"}))
    assert '{"checked":true}' in claim_text(
        Assertion("element_state", {"selector": "#n", "state": {"checked": True}})
    )
    assert "/theme" in claim_text(Assertion("http_json", {"pointer": "/theme", "equals": "dark"}))
    assert readback_text([readback("x" * 9000)]).endswith(" ...")


class Session:
    """Answers a text inspect and records it; holds one frame."""

    def __init__(self, fail_inspect: bool = False) -> None:
        self.inspects: list[InspectArgs] = []
        self._fail = fail_inspect

    def latest_frame(self) -> Any:
        return frame("f7")

    async def run(self, command: Any) -> Any:
        raise AssertionError("an oracle must never act")

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        self.inspects.append(args)
        if self._fail:
            raise RuntimeError("no text readback")
        return readback("Page 3 of 5")


class FixedOracle:
    def __init__(self, verdict: CheckVerdict) -> None:
        self.verdict = verdict

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        return CheckResult(self.verdict, "inner detail", "readback:rb0")


class FixedJudge:
    model = "typesafe/jev-1.16"

    def __init__(self, verdict: CheckVerdict) -> None:
        self.verdict = verdict
        self.claims: list[tuple[Claim, Evidence]] = []

    async def judge(self, claim: Claim, evidence: Evidence) -> Verdict:
        self.claims.append((claim, evidence))
        return Verdict(self.verdict, 0.93, "p(true)=0.93")


URL = Assertion("text_visible", {"text": "Page 3"})


async def test_judged_oracle_resolves_unknown_screen_checks() -> None:
    judge = FixedJudge(PASS)
    session = Session()
    out = await JudgedOracle(FixedOracle(UNKNOWN), judge).check(URL, session)
    assert out.verdict is PASS
    assert out.evidence_ref == "judge:typesafe/jev-1.16 c=0.93 frame:f7"
    assert "inner detail" in out.detail
    ((claim, evidence),) = judge.claims
    assert claim.assertion == URL
    assert [f.frame_id for f in evidence.frames] == ["f7"]
    assert session.inspects == [InspectArgs(kind=InspectKind.TEXT)]


async def test_judged_oracle_keeps_decided_and_non_screen_verdicts() -> None:
    judge = FixedJudge(PASS)
    for inner in (PASS, FAIL):
        out = await JudgedOracle(FixedOracle(inner), judge).check(URL, Session())
        assert out.verdict is inner
    http = Assertion("http_json", {"url": "http://x", "pointer": "/a", "equals": 1})
    assert (await JudgedOracle(FixedOracle(UNKNOWN), judge).check(http, Session())).verdict is (
        UNKNOWN
    )
    url = Assertion("url_is", {"url": "http://x/table.html?page=3"})
    assert (await JudgedOracle(FixedOracle(UNKNOWN), judge).check(url, Session())).verdict is (
        UNKNOWN
    )
    assert not judge.claims
    opted_in = JudgedOracle(FixedOracle(UNKNOWN), judge, kinds={"url_is"})
    assert (await opted_in.check(url, Session())).verdict is PASS


async def test_judged_oracle_judge_unknown_or_no_readback() -> None:
    out = await JudgedOracle(FixedOracle(UNKNOWN), FixedJudge(UNKNOWN)).check(URL, Session())
    assert out == CheckResult(UNKNOWN, "inner detail", "readback:rb0")
    judge = FixedJudge(FAIL)
    out = await JudgedOracle(FixedOracle(UNKNOWN), judge).check(URL, Session(fail_inspect=True))
    assert out.verdict is FAIL
    assert judge.claims[0][1].readbacks == ()


def config(tmp: Path, **keys: str) -> Config:
    models = {
        "planner": ModelRef.parse("anthropic:claude-sonnet-5-5"),
        "judge": ModelRef.parse(keys.pop("judge", "anthropic:claude-sonnet-5-5")),
    }
    secrets: Mapping[str, Any] = {k: Secret(v) for k, v in keys.items()}
    return Config(home=tmp, models=models, **secrets)


def test_default_oracle_uses_a_decisions_judge_only_when_configured(tmp_path: Path) -> None:
    plain = config(tmp_path, anthropic_api_key="sk-a")
    assert isinstance(_default_oracle(plain, None), ReadbackOracle)
    assert isinstance(_default_oracle(plain, FixedJudge(PASS)), JudgedOracle)
    jev = config(
        tmp_path,
        anthropic_api_key="sk-a",
        openrouter_api_key="sk-o",
        judge="openrouter:typesafe/jev-1.16",
    )
    assert isinstance(_default_oracle(jev, None), JudgedOracle)
    assert isinstance(make_judge(plain), ChatJudge)
    assert isinstance(make_judge(jev), DecisionsJudge)
    with pytest.raises(ConfigError):  # no OpenRouter key
        make_judge(config(tmp_path, judge="openrouter:typesafe/jev-1.16"))


async def test_judges_record_their_calls_for_the_trace() -> None:
    client, _ = decisions(0.97)
    jev = DecisionsJudge(client, "typesafe/jev-1.16")
    await jev.judge(CLAIM, EVIDENCE)
    (call,) = jev.drain_model_calls()
    assert (call.provider, call.model) == ("openrouter", "typesafe/jev-1.16")
    assert call.input_tokens == 1500 and call.cost_usd == pytest.approx(3.2e-05)
    assert call.finished_ns >= call.started_ns and call.error is None
    assert jev.drain_model_calls() == []
    failing, _ = decisions(0.9, status=500)
    broken = DecisionsJudge(failing, "m")
    await broken.judge(CLAIM, EVIDENCE)
    assert broken.drain_model_calls()[0].error

    provider = ScriptedProvider(
        [
            ModelEvent(ModelEventKind.TEXT, text='{"verdict": "pass", "confidence": 0.9}'),
            ModelEvent(ModelEventKind.USAGE, input_tokens=900, cached_tokens=800, output_tokens=12),
            ModelEvent(ModelEventKind.DONE),
        ],
        [ModelEvent(ModelEventKind.ERROR, error="overloaded")],
    )
    chat = ChatJudge(provider, "claude-sonnet-5-5")
    await chat.judge(CLAIM, EVIDENCE)
    await chat.judge(CLAIM, EVIDENCE)
    ok, err = chat.drain_model_calls()
    assert (ok.provider, ok.input_tokens, ok.cached_tokens, ok.output_tokens) == (
        "anthropic",
        900,
        800,
        12,
    )
    assert ok.error is None and err.error == "judge error: overloaded"


async def test_judged_oracle_forwards_judge_calls() -> None:
    client, _ = decisions(0.97)
    oracle = JudgedOracle(FixedOracle(UNKNOWN), DecisionsJudge(client, "typesafe/jev-1.16"))
    await oracle.check(URL, Session())
    assert len(oracle.drain_model_calls()) == 1
    assert JudgedOracle(FixedOracle(UNKNOWN), FixedJudge(PASS)).drain_model_calls() == []
