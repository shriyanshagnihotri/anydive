"""Synthetic C-7 trace events for the trace store tests (R-8: no real screen content)."""

from __future__ import annotations

import json
from typing import Any

from anydive.proto import TraceEvent, TraceKind

RUN = "r-synth"
TYPED = "hunter2-typed-text"
SECRET = "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 2


def ev(kind: TraceKind, row: dict[str, Any], run_id: str = RUN) -> TraceEvent:
    return TraceEvent(run_id=run_id, kind=kind, row=row)


def run_row(outcome: str, finished: str | None = None) -> TraceEvent:
    return ev(
        TraceKind.RUN,
        {
            "run_id": RUN,
            "started_at": "2026-12-20T10:00:00+00:00",
            "finished_at": finished,
            "target": "browser",
            "policy_hash": "",
            "config_hash": "",
            "outcome": outcome,
            "version": "0.1.0",
        },
    )


def command(cid: str, ctype: str, args: dict[str, Any], ready_us: int) -> TraceEvent:
    return ev(
        TraceKind.COMMAND,
        {
            "id": cid,
            "batch": "b1",
            "call_id": "toolu_1",
            "revision": 1,
            "based_on_frame": "f1",
            "type": ctype,
            "args_json": json.dumps(args),
            "announced_us": ready_us - 100,
            "ready_us": ready_us,
        },
    )


def result(cid: str, started: int, finished: int, error: str | None = None) -> TraceEvent:
    return ev(
        TraceKind.RESULT,
        {
            "id": cid,
            "status": "failed" if error else "succeeded",
            "error_code": error,
            "started_us": started,
            "finished_us": finished,
            "queue_wait_us": 300,
        },
    )


def model_call(n: int, role: str, start: int, end: int, cost: float) -> TraceEvent:
    return ev(
        TraceKind.MODEL_CALL,
        {
            "call_id": f"{RUN}-m{n}",
            "role": role,
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "started_us": start,
            "first_token_us": start + 400_000,
            "first_action_us": start + 900_000,
            "finished_us": end,
            "input_tokens": 1000,
            "cached_tokens": 800,
            "output_tokens": 50,
            "cost_usd": cost,
        },
    )


def synthetic_run() -> list[TraceEvent]:
    """A short web-form run: two model calls, a typed value, a launch with a query string, a
    denied approval, a stale rejection, two checks, an error event."""
    return [
        run_row("running"),
        ev(
            TraceKind.INSTRUCTION,
            {
                "run_id": RUN,
                "revision": 1,
                "source": "text",
                "text": "Fill the order form",
                "at_us": 10,
            },
        ),
        ev(
            TraceKind.FRAME,
            {
                "frame_id": "f1",
                "captured_at_us": 1_000,
                "display": "main",
                "width": 1280,
                "height": 800,
                "hash": "aa500073e99cc68f",
            },
        ),
        model_call(1, "planner", 100_000, 1_500_000, 0.012),
        command("c1", "launch", {"url": f"http://127.0.0.1:8000/form?session={SECRET}"}, 1_000_000),
        command("c2", "click", {"x": 10, "y": 20}, 1_001_000),
        command("c3", "text", {"text": TYPED}, 1_002_000),
        result("c1", 2_000, 50_000),
        result("c2", 60_000, 100_000),
        result("c3", 110_000, 300_000),
        ev(
            TraceKind.APPROVAL,
            {
                "command_id": "c2",
                "class": "submit",
                "requested_us": 1_001_500,
                "decided_us": 1_002_500,
                "decision": "deny",
                "by": "overlay",
            },
        ),
        ev(
            TraceKind.FRAME,
            {
                "frame_id": "f2",
                "captured_at_us": 400_000,
                "display": "main",
                "width": 1280,
                "height": 800,
                "hash": "bb500073e99cc68f",
            },
        ),
        model_call(2, "easy", 2_000_000, 2_600_000, 0.001),
        command("c4", "press", {"key": "Return"}, 2_500_000),
        command("c5", "stop", {"outcome": "success"}, 2_501_000),
        result("c4", 1_400_000, 1_440_000),
        result("c5", 1_450_000, 1_450_100),
        result("c9", 1_460_000, 1_460_100, error="stale_frame"),
        ev(
            TraceKind.CHECK,
            {
                "check_id": f"{RUN}-k1",
                "assertion_json": json.dumps(
                    {"kind": "text_visible", "text": "Order confirmed"}, sort_keys=True
                ),
                "kind": "text_visible",
                "started_us": 2_700_000,
                "finished_us": 2_710_000,
                "verdict": "pass",
                "evidence_ref": "readback:i1",
            },
        ),
        ev(
            TraceKind.CHECK,
            {
                "check_id": f"{RUN}-k2",
                "assertion_json": json.dumps(
                    {
                        "kind": "http_json",
                        "url": "http://127.0.0.1:8000/api?token=abc123def456",
                        "pointer": "/ok",
                        "equals": True,
                    },
                    sort_keys=True,
                ),
                "kind": "http_json",
                "started_us": 2_710_000,
                "finished_us": 2_720_000,
                "verdict": "fail",
                "evidence_ref": "http:http://127.0.0.1:8000/api?token=abc123def456",
            },
        ),
        model_call(3, "judge", 2_720_000, 2_900_000, 0.002),
        ev(
            TraceKind.EVENT,
            {
                "at_us": 2_950_000,
                "kind": "error",
                "detail_json": json.dumps({"source": "model", "detail": f"auth {SECRET}"}),
            },
        ),
        run_row("failure", "2026-12-20T10:00:03+00:00"),
    ]
