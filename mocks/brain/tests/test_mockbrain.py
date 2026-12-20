"""Unit tests for the mock brain (A-1.4): scenario parsing and executor invariants."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mockbrain.conn import Connection
from mockbrain.scenario import load, subset

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = sorted((ROOT / "tests" / "conformance" / "scenarios").glob("*.yaml"))


def env(seq: int, mtype: str, body: dict[str, Any], session: str = "s1") -> str:
    return json.dumps(
        {"v": 0, "type": mtype, "session": session, "seq": seq, "ts_us": seq * 10, "body": body}
    )


HELLO = {
    "protocol_versions": ["0.1"],
    "executor_version": "t",
    "target": "fake",
    "displays": [{"id": "main", "width": 100, "height": 100, "scale": 1, "primary": True}],
    "capabilities": {
        "inspect_kinds": [],
        "image_formats": ["png"],
        "overlay": False,
        "human_input": False,
    },
    "commands": ["press"],
    "limits": {
        "freshness_ms": 1500,
        "max_wait_ms": 10000,
        "text_chunk_chars": 32,
        "default_deadline_ms": 30000,
    },
}


def result(cid: str, **extra: Any) -> dict[str, Any]:
    return {"id": cid, "status": "succeeded", "held_modifiers": [], **extra}


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_every_scenario_parses(path: Path) -> None:
    sc = load(path)
    assert sc.name == path.stem
    assert sc.covers and sc.steps
    if sc.screen:
        triggers = sc.screen.get("triggers", [])
        assert all("on" in t for t in triggers), "YAML `on:` must stay a string key"


def test_subset() -> None:
    assert subset({"a": 1, "b": {"c": 2}}, {"a": 1, "b": {"c": 2, "d": 3}, "e": 4})
    assert not subset({"a": 1}, {"a": 2})
    assert not subset({"b": {"c": 2}}, {"b": 5})


def fresh() -> Connection:
    c = Connection("ws://unused", "t")
    c.ready_sent = True
    c.max_fps = 10
    return c


def test_clean_stream_has_no_violations() -> None:
    c = fresh()
    c._track({"id": "c1", "state": "ready", "type": "press"})
    c._track({"id": "c2", "state": "announced", "type": "press"})
    c._track({"id": "c2", "state": "ready", "type": "press"})
    c._receive(env(1, "hello", HELLO))
    c._receive(env(2, "result", result("c1")))
    c._receive(env(3, "result", result("c2")))
    assert c.violations == []


@pytest.mark.parametrize(
    ("messages", "rule"),
    [
        ([("result", result("c1"))], "C-1 hello"),
        ([("hello", HELLO), ("result", result("c2")), ("result", result("c1"))], "C-1 rule 2"),
        ([("hello", HELLO), ("result", result("c1")), ("result", result("c1"))], "C-1 result"),
        (
            [("hello", HELLO), ("result", {"id": "c1", "status": "failed", "held_modifiers": []})],
            "C-1 schema",
        ),
        ([("hello", HELLO), ("result", result("zz"))], "C-1 result"),
    ],
)
def test_invariant_violations(messages: list[tuple[str, dict[str, Any]]], rule: str) -> None:
    c = fresh()
    c._track({"id": "c1", "state": "ready", "type": "press"})
    c._track({"id": "c2", "state": "ready", "type": "press"})
    for i, (mtype, body) in enumerate(messages, 1):
        c._receive(env(i, mtype, body))
    assert any(rule in v for v in c.violations), c.violations


def test_seq_gap_and_session_change() -> None:
    c = fresh()
    c._receive(env(1, "hello", HELLO))
    c._receive(env(3, "error", {"code": "internal", "detail": "x"}))
    c._receive(env(4, "error", {"code": "internal", "detail": "x"}, session="other"))
    assert any("seq 3 after 1" in v for v in c.violations)
    assert any("session other" in v for v in c.violations)


def test_duplicate_result_allowed_only_for_resent_id() -> None:
    c = fresh()
    c._track({"id": "c1", "state": "ready", "type": "press"})
    c._receive(env(1, "hello", HELLO))
    c._receive(env(2, "result", result("c1")))
    c._track({"id": "c1", "state": "ready", "type": "press"})
    dup = {"id": "c1", "status": "rejected", "error_code": "duplicate_id", "held_modifiers": []}
    c._receive(env(3, "result", dup))
    assert c.violations == []
    c._receive(env(4, "result", dup))
    assert any("more than one result" in v for v in c.violations)


def test_frame_rules() -> None:
    c = fresh()
    c._receive(env(1, "hello", HELLO))
    img = {"format": "png", "data": ""}
    f = {
        "frame_id": "f1",
        "captured_at_us": 0,
        "display": "main",
        "width": 10,
        "height": 10,
        "hash": "aa",
        "image": img,
    }
    c._receive(env(2, "frame", f))
    c._receive(env(3, "frame", {**f, "frame_id": "f2", "captured_at_us": 1000}))
    assert any("without a change" in v for v in c.violations)
    assert any("faster than max_fps" in v for v in c.violations)


def test_example_scenario_parses() -> None:
    sc = load(ROOT / "mocks" / "brain" / "examples" / "smoke.yaml")
    assert sc.portable and sc.handshake == "full"
