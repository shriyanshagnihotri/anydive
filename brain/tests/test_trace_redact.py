"""A-8.5 redaction rules."""

from __future__ import annotations

import json

import pytest

from anydive.proto import TraceEvent, TraceKind
from anydive.trace.redact import REDACTED, redact_event, redact_text, redact_url, redact_value


@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("key sk-ant-api03-abcdefghijklmnopqrstuv done", "abcdefghijklmnop"),
        ("token ghp_abcdefghijklmnopqrstuvwxyz0123 x", "ghp_abcdefghij"),
        ("AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGH"),
        ("xoxb-1234567890-abcdef", "xoxb-1234567890"),
        ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
        ("eyJhbGciOi.eyJzdWIiOiIx.SflKxwRJSM", "eyJhbGciOi"),
        ("password=hunter2!", "hunter2!"),
        ("api_key: s3cr3t", "s3cr3t"),
        ("id 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", "9f86d0818"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----", "MIIE"),
    ],
)
def test_secret_looking_text_is_removed(text: str, gone: str) -> None:
    out = redact_text(text)
    assert gone not in out
    assert REDACTED in out


def test_plain_text_is_kept() -> None:
    for text in ("Fill the order form", "Order confirmed", "aa500073e99cc68f", "Return"):
        assert redact_text(text) == text


def test_urls_lose_query_fragment_and_user_info() -> None:
    assert redact_url("https://u:p@Example.com:8443/a/b?x=1#frag") == (
        "https://example.com:8443/a/b?[redacted]"
    )
    assert redact_url("http://127.0.0.1/x") == "http://127.0.0.1/x"
    assert redact_text("open http://h/p?q=1 now") == "open http://h/p?[redacted] now"


def test_secret_named_keys_are_removed_recursively() -> None:
    value = {"headers": {"Authorization": "x", "Accept": "json"}, "password": "p", "n": [1]}
    assert redact_value(value) == {
        "headers": {"Authorization": REDACTED, "Accept": "json"},
        "password": REDACTED,
        "n": [1],
    }


def test_typed_text_becomes_its_length_and_original_is_unchanged() -> None:
    row = {
        "id": "c1",
        "batch": "b",
        "revision": 1,
        "type": "text",
        "args_json": json.dumps({"text": "my secret answer"}),
    }
    event = TraceEvent(run_id="r", kind=TraceKind.COMMAND, row=row)
    out = redact_event(event)
    assert json.loads(out.row["args_json"]) == {"text_length": 16}
    assert json.loads(event.row["args_json"]) == {"text": "my secret answer"}


def test_numbers_and_ids_survive() -> None:
    row = {
        "call_id": "r-m1",
        "role": "planner",
        "provider": "anthropic",
        "model": "m",
        "started_us": 5,
        "input_tokens": 10,
        "cached_tokens": 2,
        "output_tokens": 3,
        "cost_usd": 0.5,
    }
    event = TraceEvent(run_id="r", kind=TraceKind.MODEL_CALL, row=row)
    assert redact_event(event).row == row


def test_instruction_text_becomes_length_and_hash() -> None:
    from anydive.trace.redact import fingerprint

    row = {"revision": 1, "source": "voice", "text": "Email Ana Lima her invoice", "at_us": 3}
    out = redact_event(TraceEvent(run_id="r", kind=TraceKind.INSTRUCTION, row=row)).row
    assert out["text"] == fingerprint("Email Ana Lima her invoice")
    assert out["text"].startswith("[redacted: 26 chars, sha256:")
    assert "Ana" not in out["text"]
    assert fingerprint("a") != fingerprint("b") and fingerprint("a") == fingerprint("a")


def test_screen_text_that_echoes_input_is_fingerprinted_in_checks() -> None:
    from anydive.trace.redact import fingerprint

    def check(assertion: dict[str, object]) -> dict[str, object]:
        row = {
            "check_id": "k",
            "assertion_json": json.dumps(assertion),
            "kind": "x",
            "started_us": 1,
            "verdict": "pass",
        }
        out = redact_event(TraceEvent(run_id="r", kind=TraceKind.CHECK, row=row)).row
        return dict(json.loads(str(out["assertion_json"])))

    seen = check({"kind": "text_visible", "text": "Ana Lima"})
    assert seen == {"kind": "text_visible", "text": fingerprint("Ana Lima")}
    state = check(
        {
            "kind": "element_state",
            "selector": "#name",
            "state": {"value": "Ana Lima", "text": "Ana", "enabled": True},
        }
    )
    assert state["selector"] == "#name"
    assert state["state"] == {
        "value": fingerprint("Ana Lima"),
        "text": fingerprint("Ana"),
        "enabled": True,
    }


def test_stop_reasons_and_check_values_that_echo_typed_text_are_fingerprinted() -> None:
    """G-2: the planner's stop reason and an http_json or file check value can repeat what was
    typed ("Buy oat milk"); the export keeps their length and hash only."""
    stop = TraceEvent(
        run_id="r",
        kind=TraceKind.COMMAND,
        row={
            "id": "c9",
            "batch": "b",
            "revision": 1,
            "type": "stop",
            "args_json": json.dumps({"outcome": "done", "reason": 'Added "Buy oat milk".'}),
        },
    )
    out = json.loads(redact_event(stop).row["args_json"])
    assert out["outcome"] == "done"
    assert out["reason"].startswith("[redacted: 21 chars, sha256:")
    for assertion, key in (
        (
            {"kind": "http_json", "url": "http://h/s", "pointer": "/t", "equals": "Buy oat milk"},
            "equals",
        ),
        ({"kind": "file_exists", "path": "m.txt", "contains": "Buy oat milk"}, "contains"),
    ):
        check = TraceEvent(
            run_id="r",
            kind=TraceKind.CHECK,
            row={
                "check_id": "k",
                "kind": assertion["kind"],
                "verdict": "pass",
                "assertion_json": json.dumps(assertion),
            },
        )
        redacted = redact_event(check).row["assertion_json"]
        assert "oat milk" not in redacted
        assert json.loads(redacted)[key].startswith("[redacted: 12 chars")
    numeric = {"kind": "http_json", "url": "http://h/s", "pointer": "/n", "equals": 3}
    check = TraceEvent(
        run_id="r",
        kind=TraceKind.CHECK,
        row={
            "check_id": "k",
            "kind": "http_json",
            "verdict": "pass",
            "assertion_json": json.dumps(numeric),
        },
    )
    assert json.loads(redact_event(check).row["assertion_json"])["equals"] == 3


def test_verify_event_details_that_quote_check_values_are_fingerprinted() -> None:
    """G-2 follow-up: the verify note quotes the expected value ("Juniper"), which was typed."""
    detail = 'checks did not pass (http_json {"equals": "Juniper", "pointer": "/display_name"})'
    event = TraceEvent(
        run_id="r",
        kind=TraceKind.EVENT,
        row={
            "at_us": 1,
            "kind": "error",
            "detail_json": json.dumps({"source": "verify", "detail": detail}),
        },
    )
    out = json.loads(redact_event(event).row["detail_json"])
    assert out["source"] == "verify"
    assert "Juniper" not in out["detail"] and out["detail"].startswith("[redacted: ")
    other = TraceEvent(
        run_id="r",
        kind=TraceKind.EVENT,
        row={
            "at_us": 1,
            "kind": "error",
            "detail_json": json.dumps({"source": "model", "detail": "x"}),
        },
    )
    assert json.loads(redact_event(other).row["detail_json"])["detail"] == "x"
