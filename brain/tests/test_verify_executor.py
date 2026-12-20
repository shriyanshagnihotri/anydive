"""A-8.3 oracles against the real executor (not the mock): ``--target fake`` always, and
``--target browser`` with the bench fixture pages when ``ANYDIVE_BROWSER_TESTS=1``.

Includes the seeded wrong outcome: the planner declares the task done although the page never
confirmed it, and ``run_task`` (with its default oracle) reports the run failed (D-10).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import http.server
import os
import threading
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from a5_planner_helpers import ScriptedProvider, turn
from a8_executor import REPO, build_executor, real_executor

from anydive.config import load_config
from anydive.interfaces import Assertion, CheckVerdict
from anydive.loop import Budgets, LoopTimings, RunOutcome, run_task
from anydive.loop.client import ExecutorClient
from anydive.proto import (
    CaptureOptions,
    Command,
    CommandState,
    CommandType,
    ImageFormat,
    ResultStatus,
    TraceEvent,
    TraceKind,
)
from anydive.proto import RunOutcome as Outcome
from anydive.verify import ReadbackOracle

PASS, FAIL, UNKNOWN = CheckVerdict.PASS, CheckVerdict.FAIL, CheckVerdict.UNKNOWN
CAPTURE = CaptureOptions(max_fps=4, max_width=1280, format=ImageFormat.PNG)
FINISH = ("tf", "finish", {"outcome": "done", "reason": "Order ORD-9348 confirmed"})
FIXTURES = REPO / "bench" / "fixtures" / "web"


@pytest.fixture(scope="session")
def executor_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_executor(tmp_path_factory.mktemp("a8-executor"))


@contextlib.asynccontextmanager
async def session(url: str) -> AsyncIterator[ExecutorClient]:
    client = ExecutorClient(url, CAPTURE, interactive=False)
    await client.connect()
    try:
        yield client
    finally:
        await client.close()


async def seeded_run(url: str, tmp_path: Path, assertions: list[Assertion], **kw: Any) -> Any:
    """run_task with a planner that declares success at once, and the default oracle."""
    trace = tmp_path / "trace.jsonl"
    # this planner cannot repair, so verify-and-repair (A-6.9) is off: the end check decides
    (tmp_path / "anydive.toml").write_text("[loop]\nmax_repairs = 0\n")
    outcome = await asyncio.wait_for(
        run_task(
            "Place the order",
            load_config(env={"ANYDIVE_HOME": str(tmp_path)}),
            executor_url=url,
            provider=ScriptedProvider(turn(FINISH)),
            run_id="seeded",
            assertions=assertions,
            trace_path=trace,
            budgets=Budgets(max_steps=5),
            time_limit_s=60,
            timings=LoopTimings(settle_s=0.2),
            interactive=False,
            **kw,
        ),
        90,
    )
    rows = [TraceEvent.model_validate_json(line) for line in trace.read_text().splitlines()]
    checks = [r.row for r in rows if r.kind is TraceKind.CHECK]
    return outcome, checks


# --- fake target ------------------------------------------------------------------------------

CONFIRMED = {
    "text": {"text": "Order confirmed\nReference ORD-9348"},
    "dom": {
        "nodes": [
            {
                "role": "status",
                "name": "Order confirmed",
                "attributes": {"id": "confirmation"},
                "children": [
                    {"role": "definition", "name": "Pro", "attributes": {"id": "summary-plan"}},
                ],
            }
        ]
    },
    "accessibility": {
        "nodes": [{"role": "checkbox", "name": "I accept the terms", "states": ["checked"]}]
    },
}
NOT_CONFIRMED = {
    "text": {"text": "Order form\nSubmit order"},
    "dom": {"nodes": []},
}


def fake_args(tmp_path: Path, readbacks: dict[str, Any], url: str | None = None) -> list[str]:
    import json

    script: dict[str, Any] = {"readbacks": readbacks}
    if url is not None:
        script["url"] = url  # readback.url, RFC 0004
    path = tmp_path / f"fake-{len(list(tmp_path.iterdir()))}.json"
    path.write_text(json.dumps(script), encoding="utf-8")
    return ["--target", "fake", "--fake-script", str(path)]


async def test_fake_target_verdicts_per_kind(executor_bin: Path, tmp_path: Path) -> None:
    oracle = ReadbackOracle()
    note = tmp_path / "note.txt"
    note.write_text("AnyDive was here.", encoding="utf-8")
    cases = [
        (Assertion("text_visible", {"text": "order confirmed"}), PASS),
        (Assertion("text_visible", {"text": "Order failed"}), FAIL),
        (Assertion("element_state", {"selector": "#summary-plan", "state": {"text": "Pro"}}), PASS),
        (Assertion("element_state", {"selector": "#summary-plan", "state": {"text": "Max"}}), FAIL),
        (Assertion("element_state", {"selector": "#summary-plan", "state": {"hue": 1}}), UNKNOWN),
        (
            Assertion(
                "element_state",
                {"role": "checkbox", "name": "terms", "state": {"checked": True}},
            ),
            PASS,
        ),
        (Assertion("url_is", {"url": "http://127.0.0.1/form.html#confirmed"}), PASS),
        (Assertion("url_is", {"url": "http://127.0.0.1/form.html"}), FAIL),
        (Assertion("file_exists", {"path": str(note), "contains": "was here"}), PASS),
        (Assertion("file_exists", {"path": str(tmp_path / "nope.txt")}), FAIL),
    ]
    async with (
        real_executor(
            executor_bin,
            *fake_args(tmp_path, CONFIRMED, url="http://127.0.0.1/form.html#confirmed"),
        ) as url,
        session(url) as s,
    ):
        assert s.hello is not None and s.hello.target == "fake"
        got = [(await oracle.check(a, s)).verdict for a, _ in cases]
    assert got == [want for _, want in cases]


async def test_fake_target_without_text_readback_is_unknown(
    executor_bin: Path, tmp_path: Path
) -> None:
    import json

    script = tmp_path / "no-text.json"
    script.write_text(json.dumps({"inspect_kinds": ["still"]}), encoding="utf-8")
    async with (
        real_executor(executor_bin, "--target", "fake", "--fake-script", str(script)) as url,
        session(url) as s,
    ):
        r = await ReadbackOracle().check(Assertion("text_visible", {"text": "x"}), s)
    assert r.verdict is UNKNOWN


async def test_seeded_wrong_outcome_on_fake_is_reported_failed(
    executor_bin: Path, tmp_path: Path
) -> None:
    assertions = [
        Assertion("text_visible", {"text": "Order confirmed"}),
        Assertion("element_state", {"selector": "#summary-plan", "state": {"text": "Pro"}}),
    ]
    async with real_executor(executor_bin, *fake_args(tmp_path, NOT_CONFIRMED)) as url:
        outcome, checks = await seeded_run(url, tmp_path, assertions, target="fake")
    assert isinstance(outcome, RunOutcome)
    assert outcome.outcome is Outcome.FAILURE, outcome
    assert outcome.reason == "an assertion failed"
    assert not outcome.verified
    assert [c.verdict for c in outcome.checks] == [FAIL, FAIL]
    assert [c["verdict"] for c in checks] == ["fail", "fail"]
    assert all(c["evidence_ref"].startswith("readback:") for c in checks)


async def test_confirmed_run_on_fake_is_verified(executor_bin: Path, tmp_path: Path) -> None:
    assertions = [
        Assertion("text_visible", {"text": "Order confirmed"}),
        Assertion("element_state", {"selector": "#summary-plan", "state": {"text": "Pro"}}),
    ]
    async with real_executor(executor_bin, *fake_args(tmp_path, CONFIRMED)) as url:
        outcome, _ = await seeded_run(url, tmp_path, assertions, target="fake")
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.verified


# --- browser target ---------------------------------------------------------------------------

browser = pytest.mark.skipif(
    os.environ.get("ANYDIVE_BROWSER_TESTS") != "1",
    reason="set ANYDIVE_BROWSER_TESTS=1 (and ANYDIVE_BROWSER_TESTS_CHROME) to run",
)


@pytest.fixture(scope="module")
def fixture_site() -> Iterator[str]:
    handler = functools.partial(
        _QuietHandler,
        directory=str(FIXTURES),
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass


def browser_args() -> list[str]:
    args = ["--target", "browser"]
    chrome = os.environ.get("ANYDIVE_BROWSER_TESTS_CHROME")
    if chrome:
        args += ["--target-opt", f"chrome={chrome}", "--target-opt", "no-sandbox=true"]
    return args


def order_assertions(base: str, plan: str = "Pro", qty: str = "2") -> list[Assertion]:
    return [
        Assertion("text_visible", {"text": "Order confirmed"}),
        Assertion("element_state", {"selector": "#summary-plan", "state": {"text": plan}}),
        Assertion("element_state", {"selector": "#summary-quantity", "state": {"text": qty}}),
        Assertion("element_state", {"selector": "#summary-contact", "state": {"text": "phone"}}),
        Assertion("url_is", {"url": f"{base}/form.html#confirmed"}),
    ]


async def _do(s: ExecutorClient, ctype: CommandType, args: dict[str, Any]) -> None:
    cid = s.new_id("t")
    result = await s.run(
        Command(
            id=cid, batch=cid, revision=s.revision, state=CommandState.READY, type=ctype, args=args
        )
    )
    assert result.status is ResultStatus.SUCCEEDED, result


async def fill_form(s: ExecutorClient, base: str) -> None:
    """The keyboard sequence of A-4's form-fill e2e: Ada, Pro, 2 seats, phone, terms, submit."""
    await _do(s, CommandType.LAUNCH, {"url": f"{base}/form.html"})
    await asyncio.sleep(0.5)
    steps: list[tuple[str, Any]] = [
        ("k", ["Tab"]), ("t", "Ada Lovelace"), ("k", ["Tab"]), ("t", "ada@example.test"),
        ("k", ["Tab"]), ("t", "never-read-back-pw"), ("k", ["Tab"]), ("t", "p"),
        ("k", ["Tab"]), ("k", ["End"]), ("k", ["Backspace"]), ("t", "2"), ("k", ["Tab"]),
        ("k", ["ArrowRight"]), ("k", ["Tab"]), ("t", "Ring after six"), ("k", ["Tab"]),
        ("k", [" "]), ("k", ["Tab"]), ("k", [" "]), ("k", ["Tab"]), ("k", ["Enter"]),
    ]  # fmt: skip
    for kind, arg in steps:
        if kind == "k":
            await _do(s, CommandType.PRESS, {"keys": arg})
        else:
            await _do(s, CommandType.TEXT, {"text": arg})
    await asyncio.sleep(0.5)


@browser
async def test_browser_form_verdicts_before_and_after_submit(
    executor_bin: Path, fixture_site: str
) -> None:
    oracle = ReadbackOracle()
    async with real_executor(executor_bin, *browser_args(), start_s=30) as url, session(url) as s:
        await _do(s, CommandType.LAUNCH, {"url": f"{fixture_site}/form.html"})
        before = [(await oracle.check(a, s)).verdict for a in order_assertions(fixture_site)]
        await fill_form(s, fixture_site)
        after = [(await oracle.check(a, s)).verdict for a in order_assertions(fixture_site)]
        wrong = [
            (await oracle.check(a, s)).verdict
            for a in order_assertions(fixture_site, plan="Basic", qty="3")
        ]
        gone = await oracle.check(
            Assertion("element_state", {"selector": "#name", "state": {"visible": False}}), s
        )
    # url_is reads readback.url (RFC 0004): form.html before, form.html#confirmed after.
    assert before == [FAIL, FAIL, FAIL, FAIL, FAIL]
    assert after == [PASS, PASS, PASS, PASS, PASS]
    assert wrong == [PASS, FAIL, FAIL, PASS, PASS]
    assert gone.verdict is PASS  # the form is gone after submitting


@browser
async def test_browser_checkbox_state(executor_bin: Path, fixture_site: str) -> None:
    oracle = ReadbackOracle()
    on = Assertion("element_state", {"selector": "#notifications", "state": {"checked": True}})
    off = Assertion("element_state", {"selector": "#notifications", "state": {"checked": False}})
    by_name = Assertion(
        "element_state",
        {"role": "checkbox", "name": "Email notifications", "state": {"checked": True}},
    )
    async with real_executor(executor_bin, *browser_args(), start_s=30) as url, session(url) as s:
        await _do(s, CommandType.LAUNCH, {"url": f"{fixture_site}/settings.html?notifications=1"})
        await asyncio.sleep(0.3)
        got = [(await oracle.check(a, s)).verdict for a in (on, off, by_name)]
    assert got == [PASS, FAIL, PASS]


@browser
async def test_browser_seeded_wrong_outcome_is_reported_failed(
    executor_bin: Path, fixture_site: str, tmp_path: Path
) -> None:
    async with real_executor(executor_bin, *browser_args(), start_s=30) as url:
        outcome, checks = await seeded_run(
            url,
            tmp_path,
            order_assertions(fixture_site, qty="3"),
            target="browser",
            start_url=f"{fixture_site}/form.html",
        )
    assert outcome.outcome is Outcome.FAILURE, outcome
    assert [c["verdict"] for c in checks] == ["fail", "fail", "fail", "fail", "fail"]


def _images(value: Any) -> list[str]:
    """Every base64 image payload in a planner request."""
    if isinstance(value, dict):
        src = value.get("source")
        found = [src["data"]] if isinstance(src, dict) and isinstance(src.get("data"), str) else []
        return found + [d for v in value.values() for d in _images(v)]
    if isinstance(value, list | tuple):
        return [d for v in value for d in _images(v)]
    return []


@browser
async def test_browser_run_after_a_confirmed_run_starts_on_start_url(
    executor_bin: Path, fixture_site: str, tmp_path: Path
) -> None:
    """A-10's report: the tab outlives a session, so run 2's first frame is run 1's confirmation
    page. The planner's first observation must show start_url only (executor: the launch result
    waits for a fresh frame; client: frames from before the launch are dropped)."""
    async with real_executor(executor_bin, *browser_args(), start_s=30) as url:
        # Run 1 ends on the confirmation page.
        async with session(url) as s:
            await fill_form(s, fixture_site)
            assert (
                await ReadbackOracle().check(order_assertions(fixture_site)[0], s)
            ).verdict is PASS
            await asyncio.sleep(0.5)
            latest = s.latest_frame()
            assert latest is not None
            confirmed = latest.image.data
        # Precondition: a new session starts on that page.
        async with session(url) as s:
            first = await s.frames.wait_newer(None, 5.0)
            assert first is not None and first.image.data == confirmed
        # Run 2 with start_url: the planner declares success at once, so its one observation
        # is what it would have judged the task by.
        # Spare turns: a done whose checks fail gets up to two repair turns (ADR-0019).
        provider = ScriptedProvider(turn(FINISH), turn(FINISH), turn(FINISH))
        trace = tmp_path / "run2.jsonl"
        outcome = await asyncio.wait_for(
            run_task(
                "Place the order",
                load_config(env={"ANYDIVE_HOME": str(tmp_path)}),
                executor_url=url,
                provider=provider,
                run_id="run2",
                assertions=[Assertion("text_visible", {"text": "Order confirmed"})],
                trace_path=trace,
                budgets=Budgets(max_steps=5),
                time_limit_s=60,
                interactive=False,
                target="browser",
                start_url=f"{fixture_site}/form.html",
            ),
            90,
        )
    seen = _images(list(provider.requests[0].messages))
    assert seen, "the planner got no screenshot"
    assert confirmed not in seen, "the planner was shown run 1's confirmation page"
    assert outcome.outcome is Outcome.FAILURE  # the oracle reads the fresh form, not "confirmed"
