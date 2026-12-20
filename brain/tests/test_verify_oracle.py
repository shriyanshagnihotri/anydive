"""Unit tests for A-8's readback oracles (A-8.3): every C-10 kind passes, fails and is unknown.

No executor and no network: a scripted session answers ``inspect`` and refuses everything else.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from anydive.interfaces import Assertion, CheckVerdict
from anydive.loop.client import ExecutorError
from anydive.proto import (
    Capabilities,
    Command,
    FrameBody,
    HelloBody,
    ImageFormat,
    InspectArgs,
    InspectKind,
    Limits,
    ReadbackBody,
    ResultBody,
)
from anydive.verify import KINDS, ReadbackOracle
from anydive.verify import local as local_mod

PASS, FAIL, UNKNOWN = CheckVerdict.PASS, CheckVerdict.FAIL, CheckVerdict.UNKNOWN


def hello(target: str, kinds: Sequence[InspectKind]) -> HelloBody:
    return HelloBody(
        protocol_versions=["0.1"],
        executor_version="test",
        target=target,
        displays=[],
        capabilities=Capabilities(
            inspect_kinds=list(kinds),
            image_formats=[ImageFormat.PNG],
            overlay=False,
            human_input=False,
        ),
        commands=[],
        limits=Limits(
            freshness_ms=1500, max_wait_ms=10000, text_chunk_chars=32, default_deadline_ms=30000
        ),
    )


class Session:
    """ExecutorSession that answers inspect from a table and fails the test on any action."""

    def __init__(
        self,
        readbacks: Mapping[InspectKind, Mapping[str, Any]],
        *,
        target: str = "browser",
        kinds: Sequence[InspectKind] | None = None,
        truncated: bool = False,
        with_hello: bool = True,
        url: str | None = None,
    ) -> None:
        self._readbacks = readbacks
        self._truncated = truncated
        self._url = url
        self.calls: list[InspectArgs] = []
        if with_hello:
            self.hello = hello(target, list(readbacks) if kinds is None else kinds)

    def latest_frame(self) -> FrameBody | None:
        return None

    async def run(self, command: Command) -> ResultBody:
        raise AssertionError("an oracle must never act")

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        self.calls.append(args)
        payload = self._readbacks.get(args.kind)
        if payload is None:
            raise ExecutorError(f"inspect rejected: unsupported {args.kind}")
        return ReadbackBody(
            id=f"i{len(self.calls)}",
            kind=args.kind,
            payload=dict(payload),
            truncated=self._truncated,
            url=self._url,
        )


def node(role: str, name: str | None = None, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"role": role, **kw}
    if name is not None:
        out["name"] = name
    return out


CONFIRMED_TEXT = {"text": "Order confirmed\nReference ORD-9348\nPlan\nPro"}
FORM_TEXT = {"text": "Order form\nFull name\nSubmit order"}
SUMMARY_PLAN = {
    "nodes": [node("definition", "Pro", ref="#summary-plan", attributes={"id": "summary-plan"})]
}
CHECKBOX = {
    "nodes": [
        node(
            "checkbox",
            "Email notifications",
            states=["checked"],
            ref="#notifications",
            attributes={"id": "notifications", "tag": "input"},
        )
    ]
}
PASSWORD = {
    "nodes": [
        node("textbox", "Password", states=["secure"], attributes={"id": "pw", "tag": "input"})
    ]
}


async def check(
    kind: str, session: Any = None, oracle: ReadbackOracle | None = None, **params: Any
) -> Any:
    return await (oracle or ReadbackOracle()).check(Assertion(kind, params), session or Session({}))


def test_all_c10_kinds_are_covered() -> None:
    assert {"text_visible", "element_state", "url_is", "file_exists", "http_json"} == KINDS


# --- text_visible -----------------------------------------------------------------------------


async def test_text_visible_passes_ignoring_case_and_line_breaks() -> None:
    s = Session({InspectKind.TEXT: CONFIRMED_TEXT})
    r = await check("text_visible", s, text="order  CONFIRMED reference ord-9348")
    assert r.verdict is PASS, r
    assert r.evidence_ref == "readback:i1"
    assert [c.kind for c in s.calls] == [InspectKind.TEXT]


async def test_text_visible_fails_when_not_on_screen() -> None:
    r = await check("text_visible", Session({InspectKind.TEXT: FORM_TEXT}), text="Order confirmed")
    assert r.verdict is FAIL


@pytest.mark.parametrize(
    ("session", "params"),
    [
        (Session({InspectKind.TEXT: FORM_TEXT}, truncated=True), {"text": "Order confirmed"}),
        (Session({InspectKind.TEXT: FORM_TEXT}), {"text": "  "}),
        (Session({InspectKind.TEXT: FORM_TEXT}), {}),
        (Session({}, kinds=[InspectKind.STILL]), {"text": "x"}),
        (Session({}, with_hello=False), {"text": "x"}),  # inspect raises: unknown, not a crash
    ],
)
async def test_text_visible_unknown(session: Session, params: dict[str, Any]) -> None:
    assert (await check("text_visible", session, **params)).verdict is UNKNOWN


async def test_text_visible_falls_back_to_accessibility_without_reading_secure_values() -> None:
    tree = {
        "nodes": [
            node(
                "AXWindow",
                "Untitled",
                children=[
                    node("AXTextArea", value="AnyDive was here."),
                    node("AXTextField", "Password", states=["secure"], value="hunter2"),
                ],
            )
        ]
    }
    s = Session({InspectKind.ACCESSIBILITY: tree}, target="macos")
    assert (await check("text_visible", s, text="anydive was here")).verdict is PASS
    # A secure value is never matched, and absence from a tree is not proof: unknown.
    assert (await check("text_visible", s, text="hunter2")).verdict is UNKNOWN


# --- element_state ----------------------------------------------------------------------------


async def test_element_state_text_passes_by_selector_through_dom() -> None:
    s = Session({InspectKind.DOM: SUMMARY_PLAN})
    r = await check("element_state", s, selector="#summary-plan", state={"text": "pro"})
    assert r.verdict is PASS, r
    assert s.calls[0].kind is InspectKind.DOM
    assert s.calls[0].query is not None and s.calls[0].query.selector == "#summary-plan"


async def test_element_state_text_fails_on_another_value() -> None:
    s = Session({InspectKind.DOM: SUMMARY_PLAN})
    r = await check("element_state", s, selector="#summary-plan", state={"text": "Basic"})
    assert r.verdict is FAIL
    assert "'Pro'" in r.detail


async def test_element_state_fails_when_the_element_is_not_shown() -> None:
    s = Session({InspectKind.DOM: {"nodes": []}})
    r = await check("element_state", s, selector="#summary-plan", state={"text": "Pro"})
    assert r.verdict is FAIL
    gone = await check("element_state", s, selector="#summary-plan", state={"visible": False})
    assert gone.verdict is PASS


async def test_element_state_id_selector_is_checked_against_the_readback() -> None:
    # A readback that ignored the query (another element) cannot pass for #summary-plan.
    other = {"nodes": [node("definition", "Pro", attributes={"id": "summary-name"})]}
    s = Session({InspectKind.DOM: other})
    r = await check("element_state", s, selector="#summary-plan", state={"text": "Pro"})
    assert r.verdict is FAIL


async def test_element_state_checked_true_and_false() -> None:
    s = Session({InspectKind.DOM: CHECKBOX})
    yes = await check("element_state", s, selector="#notifications", state={"checked": True})
    no = await check("element_state", s, selector="#notifications", state={"checked": "false"})
    assert yes.verdict is PASS
    assert no.verdict is FAIL
    unchecked = Session({InspectKind.DOM: {"nodes": [{**CHECKBOX["nodes"][0], "states": []}]}})
    assert (
        await check("element_state", unchecked, selector="#notifications", state={"checked": False})
    ).verdict is PASS


async def test_element_state_role_and_name_through_accessibility_on_macos() -> None:
    tree = {
        "nodes": [
            node(
                "AXWindow",
                "Settings",
                children=[
                    node("AXCheckBox", "Email notifications daily"),
                    node("AXCheckBox", "Email notifications", states=["checked", "focused"]),
                ],
            )
        ]
    }
    s = Session({InspectKind.ACCESSIBILITY: tree}, target="macos")
    r = await check(
        "element_state",
        s,
        role="checkbox",
        name="email notifications",
        state={"checked": True, "enabled": True},
    )
    assert r.verdict is PASS, r
    assert s.calls[0].kind is InspectKind.ACCESSIBILITY
    # The role is matched in the brain: macOS roles are AX names.
    assert s.calls[0].query is not None and s.calls[0].query.role is None


@pytest.mark.parametrize(
    ("session", "params"),
    [
        # A selector needs dom readback; macOS has none.
        (
            Session({InspectKind.ACCESSIBILITY: CHECKBOX}, target="macos"),
            {"selector": "#notifications", "state": {"checked": True}},
        ),
        # macOS does not report "required", so its absence proves nothing.
        (
            Session({InspectKind.ACCESSIBILITY: CHECKBOX}, target="macos"),
            {"role": "checkbox", "name": "Email", "state": {"required": False}},
        ),
        # Secure values are never read.
        (Session({InspectKind.DOM: PASSWORD}), {"selector": "#pw", "state": {"value": "x"}}),
        # A cut readback string is not evidence of a different value.
        (
            Session(
                {InspectKind.DOM: {"nodes": [node("text", "Lorem ipsum…", attributes={"id": "a"})]}}
            ),
            {"selector": "#a", "state": {"text": "Lorem ipsum dolor"}},
        ),
        # Element missing from a truncated readback.
        (
            Session({InspectKind.DOM: {"nodes": []}}, truncated=True),
            {"selector": "#a", "state": {"text": "x"}},
        ),
        # Bad parameters and unknown state keys.
        (Session({InspectKind.DOM: SUMMARY_PLAN}), {"selector": "#summary-plan", "state": {}}),
        (Session({InspectKind.DOM: SUMMARY_PLAN}), {"state": {"text": "Pro"}}),
        (
            Session({InspectKind.DOM: SUMMARY_PLAN}),
            {"selector": "#summary-plan", "state": {"colour": "red"}},
        ),
        (
            Session({InspectKind.DOM: CHECKBOX}),
            {"selector": "#notifications", "state": {"checked": "maybe"}},
        ),
    ],
)
async def test_element_state_unknown(session: Session, params: dict[str, Any]) -> None:
    r = await check("element_state", session, **params)
    assert r.verdict is UNKNOWN, r


async def test_element_state_any_failing_key_fails_even_with_unknown_keys() -> None:
    s = Session({InspectKind.DOM: CHECKBOX})
    r = await check(
        "element_state", s, selector="#notifications", state={"checked": False, "colour": "red"}
    )
    assert r.verdict is FAIL


# --- url_is -----------------------------------------------------------------------------------


FORM_URL = "http://127.0.0.1:8765/form.html#confirmed"
DOM_ONLY: dict[str, Any] = {"nodes": []}


@pytest.mark.parametrize(
    ("got", "params"),
    [
        (FORM_URL, {"url": FORM_URL}),
        (FORM_URL, {"url": FORM_URL, "match": "exact"}),
        ("HTTP://127.0.0.1:80/", {"url": "http://127.0.0.1"}),
        ("https://Example.TEST:443/a?b=1", {"url": "https://example.test/a?b=1"}),
        (FORM_URL, {"url": "http://127.0.0.1:8765/form.html", "match": "prefix"}),
        (
            "http://127.0.0.1:8765/table.html?page=3",
            {"url": "http://127.0.0.1:8765/table.html?page=3"},
        ),
    ],
)
async def test_url_is_passes_from_readback_url(got: str, params: dict[str, Any]) -> None:
    s = Session({InspectKind.DOM: DOM_ONLY}, url=got)
    r = await check("url_is", s, **params)
    assert r.verdict is PASS, r
    assert r.evidence_ref == "readback:i1"
    # One small readback, never input.
    assert len(s.calls) == 1 and s.calls[0].max_nodes == 1


@pytest.mark.parametrize(
    ("got", "params"),
    [
        ("http://127.0.0.1:8765/form.html", {"url": FORM_URL}),  # fragment matters
        (FORM_URL, {"url": "http://127.0.0.1:8765/form.html"}),
        (
            "http://127.0.0.1:8765/table.html?page=2",
            {"url": "http://127.0.0.1:8765/table.html?page=3"},
        ),
        ("http://127.0.0.1:9999/form.html#confirmed", {"url": FORM_URL}),
        (
            "http://127.0.0.1:8765/other.html",
            {"url": "http://127.0.0.1:8765/form", "match": "prefix"},
        ),
    ],
)
async def test_url_is_fails_on_another_url(got: str, params: dict[str, Any]) -> None:
    r = await check("url_is", Session({InspectKind.DOM: DOM_ONLY}, url=got), **params)
    assert r.verdict is FAIL, r


@pytest.mark.parametrize("target", ["browser", "macos", "fake"])
async def test_url_is_is_unknown_when_no_url_is_reported(target: str) -> None:
    s = Session({InspectKind.TEXT: CONFIRMED_TEXT}, target=target)
    r = await check("url_is", s, url=FORM_URL)
    assert r.verdict is UNKNOWN
    assert "RFC 0004" in r.detail


async def test_url_is_falls_back_to_text_then_accessibility() -> None:
    s = Session({InspectKind.TEXT: CONFIRMED_TEXT}, url=FORM_URL)
    assert (await check("url_is", s, url=FORM_URL)).verdict is PASS
    assert s.calls[0].kind is InspectKind.TEXT
    s = Session({InspectKind.ACCESSIBILITY: {"nodes": []}}, target="macos", url=FORM_URL)
    assert (await check("url_is", s, url=FORM_URL)).verdict is PASS
    assert s.calls[0].kind is InspectKind.ACCESSIBILITY


@pytest.mark.parametrize(
    ("session", "params"),
    [
        (Session({InspectKind.DOM: DOM_ONLY}, url=FORM_URL), {}),
        (Session({InspectKind.DOM: DOM_ONLY}, url=FORM_URL), {"url": ""}),
        (Session({InspectKind.DOM: DOM_ONLY}, url=FORM_URL), {"url": FORM_URL, "match": "regex"}),
        (
            Session({InspectKind.STILL: {}}, kinds=[InspectKind.STILL], url=FORM_URL),
            {"url": FORM_URL},
        ),
        (Session({}, url=FORM_URL, kinds=[InspectKind.DOM]), {"url": FORM_URL}),  # inspect fails
    ],
)
async def test_url_is_unknown_on_bad_params_or_no_readback(
    session: Session, params: dict[str, Any]
) -> None:
    assert (await check("url_is", session, **params)).verdict is UNKNOWN


# --- file_exists ------------------------------------------------------------------------------


async def test_file_exists_pass_fail_unknown(tmp_path: Path) -> None:
    f = tmp_path / "note.txt"
    f.write_text("AnyDive was here.\n", encoding="utf-8")
    assert (await check("file_exists", path=str(f))).verdict is PASS
    assert (await check("file_exists", path=str(f), contains="was here")).verdict is PASS
    assert (await check("file_exists", path=str(f), contains="not here")).verdict is FAIL
    assert (await check("file_exists", path=str(tmp_path / "missing.txt"))).verdict is FAIL
    assert (await check("file_exists", path=str(tmp_path))).verdict is FAIL
    assert (await check("file_exists", path="relative.txt")).verdict is UNKNOWN
    assert (await check("file_exists")).verdict is UNKNOWN
    assert (await check("file_exists", path=str(f), contains=3)).verdict is UNKNOWN


async def test_file_exists_unreadable_file_is_unknown(tmp_path: Path) -> None:
    f = tmp_path / "locked.txt"
    f.write_text("x", encoding="utf-8")
    f.chmod(0)
    try:
        if f.stat().st_mode & 0o400 or _is_root():
            pytest.skip("permissions are not enforced here")
        assert (await check("file_exists", path=str(f), contains="x")).verdict is UNKNOWN
    finally:
        f.chmod(0o600)


def _is_root() -> bool:
    import os

    return hasattr(os, "geteuid") and os.geteuid() == 0


# --- http_json --------------------------------------------------------------------------------


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace the HTTP GET with a table: url -> (status, body) or an error string."""
    table: dict[str, Any] = {}
    seen: list[str] = []

    def fake_get(url: str) -> Any:
        seen.append(url)
        return table[url]

    monkeypatch.setattr(local_mod, "_get", fake_get)
    table["_seen"] = seen
    return table


async def test_http_json_pass_and_fail(http: dict[str, Any]) -> None:
    url = "http://127.0.0.1:9/api/state/r1/settings"
    http[url] = (200, b'{"theme": "dark", "count": 2, "on": true, "items": [{"a": 1}]}')
    assert (await check("http_json", url=url, pointer="/theme", equals="dark")).verdict is PASS
    assert (await check("http_json", url=url, pointer="/count", equals=2.0)).verdict is PASS
    assert (await check("http_json", url=url, pointer="/items/0/a", equals=1)).verdict is PASS
    assert (await check("http_json", url=url, pointer="/theme", equals="light")).verdict is FAIL
    assert (await check("http_json", url=url, pointer="/on", equals=1)).verdict is FAIL
    assert (await check("http_json", url=url, pointer="/count", equals="2")).verdict is FAIL
    assert (await check("http_json", url=url, pointer="/missing", equals=1)).verdict is FAIL
    http[url] = (404, b"")
    assert (await check("http_json", url=url, pointer="/theme", equals="dark")).verdict is FAIL


async def test_http_json_unknown(http: dict[str, Any]) -> None:
    url = "http://127.0.0.1:9/s"
    http[url] = "request failed: connection refused"
    assert (await check("http_json", url=url, pointer="/a", equals=1)).verdict is UNKNOWN
    http[url] = (200, b"<html>")
    assert (await check("http_json", url=url, pointer="/a", equals=1)).verdict is UNKNOWN
    http[url] = (503, b"")
    assert (await check("http_json", url=url, pointer="/a", equals=1)).verdict is UNKNOWN
    http[url] = (302, b"")
    assert (await check("http_json", url=url, pointer="/a", equals=1)).verdict is UNKNOWN
    before = len(http["_seen"])
    for params in (
        {"url": "file:///etc/passwd", "pointer": "", "equals": 1},
        {"url": url, "pointer": "/a"},
        {"pointer": "/a", "equals": 1},
    ):
        assert (await check("http_json", **params)).verdict is UNKNOWN
    limited = ReadbackOracle(http_hosts={"localhost"})
    r = await check("http_json", oracle=limited, url=url, pointer="/a", equals=1)
    assert r.verdict is UNKNOWN
    assert len(http["_seen"]) == before  # none of these sent a request


# --- the oracle as a whole --------------------------------------------------------------------


async def test_unknown_kind_and_slow_checks_are_unknown() -> None:
    assert (await check("screenshot_matches")).verdict is UNKNOWN

    class Slow(Session):
        async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> Any:
            import asyncio

            await asyncio.sleep(5)

    r = await check(
        "text_visible",
        Slow({InspectKind.TEXT: FORM_TEXT}),
        ReadbackOracle(timeout_s=0.05),
        text="x",
    )
    assert r.verdict is UNKNOWN
    assert "timed out" in r.detail
