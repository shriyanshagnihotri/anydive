"""Builders for synthetic trace rows used across the tests."""

from __future__ import annotations

import json
from typing import Any

from anydive.proto import TraceEvent

RUN = "r-test"


def ev(trace_kind: str, /, **row: Any) -> str:
    """One JSON trace line, validated through the generated model."""
    return TraceEvent.model_validate({"run_id": RUN, "kind": trace_kind, "row": row}).to_json()


def cmd(cid: str, ctype: str = "click", frame: str | None = None, **args: Any) -> str:
    """A command row."""
    row: dict[str, Any] = {
        "id": cid,
        "batch": "b1",
        "revision": 1,
        "type": ctype,
        "args_json": json.dumps(args),
    }
    if frame:
        row["based_on_frame"] = frame
    return ev("command", **row)


def res(
    cid: str,
    start_ms: float,
    dur_ms: float = 40,
    status: str = "succeeded",
    code: str | None = None,
    wait_ms: float | None = 1,
) -> str:
    """A result row with executor times in milliseconds."""
    row: dict[str, Any] = {"id": cid, "status": status}
    if status in ("succeeded", "failed"):
        row["started_us"] = int(start_ms * 1000)
        row["finished_us"] = int((start_ms + dur_ms) * 1000)
    if code:
        row["error_code"] = code
    if wait_ms is not None:
        row["queue_wait_us"] = int(wait_ms * 1000)
    return ev("result", **row)
