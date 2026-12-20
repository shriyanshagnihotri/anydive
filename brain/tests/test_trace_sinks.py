"""One approval row per command (A-8 follow-up for A-10's terminal approvals)."""

from __future__ import annotations

from anydive.proto import TraceEvent, TraceKind
from anydive.trace import OneApprovalPerCommand


class Collect:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)


def approval(cid: str, by: str, decision: str = "deny") -> TraceEvent:
    return TraceEvent(
        run_id="r",
        kind=TraceKind.APPROVAL,
        row={
            "command_id": cid,
            "class": "submit",
            "requested_us": 1,
            "decided_us": 2,
            "decision": decision,
            "by": by,
        },
    )


async def test_first_approval_per_command_wins_and_others_pass() -> None:
    inner = Collect()
    sink = OneApprovalPerCommand(inner)
    other = TraceEvent(
        run_id="r", kind=TraceKind.EVENT, row={"at_us": 1, "kind": "stop", "detail_json": "{}"}
    )
    for e in (
        approval("c1", "terminal"),
        approval("c1", "policy"),
        other,
        approval("c2", "policy"),
        approval("c2", "policy"),
    ):
        await sink.write(e)
    rows = [e.row for e in inner.events if e.kind is TraceKind.APPROVAL]
    assert [(r["command_id"], r["by"]) for r in rows] == [("c1", "terminal"), ("c2", "policy")]
    assert other in inner.events and sink.dropped == 2
