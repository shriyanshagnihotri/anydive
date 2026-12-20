"""SQLite layout of the C-7 trace store (A-8.1).

One table per C-7 table with the contract's columns, plus two columns of our own:

- ``seq``: the order the sink received the row in, across all tables, so a reader can rebuild
  the event stream exactly (``runs`` keeps the ``seq`` of its first row);
- ``row_json``: the row exactly as the loop sent it. Readers use it, so fields added to C-7
  later survive a round trip; the typed columns are for queries.

Every table also carries ``run_id``. One store holds one run in 0.1 (one directory per run), but
nothing here depends on that.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from anydive.proto import TraceKind

__all__ = ["COLUMNS", "DDL", "SCHEMA_VERSION", "TABLES"]

#: Bumped when the layout changes incompatibly; stored in ``PRAGMA user_version``.
SCHEMA_VERSION: Final = 1

#: C-7 table name per trace kind.
TABLES: Final[Mapping[TraceKind, str]] = MappingProxyType(
    {
        TraceKind.RUN: "runs",
        TraceKind.INSTRUCTION: "instructions",
        TraceKind.FRAME: "frames",
        TraceKind.MODEL_CALL: "model_calls",
        TraceKind.COMMAND: "commands",
        TraceKind.RESULT: "results",
        TraceKind.APPROVAL: "approvals",
        TraceKind.CHECK: "checks",
        TraceKind.EVENT: "events",
    }
)

#: C-7 key columns per trace kind, in contract order.
COLUMNS: Final[Mapping[TraceKind, tuple[str, ...]]] = MappingProxyType(
    {
        TraceKind.RUN: (
            "run_id",
            "started_at",
            "finished_at",
            "target",
            "policy_hash",
            "config_hash",
            "outcome",
            "version",
        ),
        TraceKind.INSTRUCTION: ("revision", "source", "text", "at_us"),
        TraceKind.FRAME: (
            "frame_id",
            "captured_at_us",
            "display",
            "width",
            "height",
            "hash",
            "stored_path",
        ),
        TraceKind.MODEL_CALL: (
            "call_id",
            "role",
            "provider",
            "model",
            "started_us",
            "first_token_us",
            "first_action_us",
            "finished_us",
            "input_tokens",
            "cached_tokens",
            "output_tokens",
            "cost_usd",
            "error",
        ),
        TraceKind.COMMAND: (
            "id",
            "batch",
            "call_id",
            "revision",
            "based_on_frame",
            "type",
            "args_json",
            "announced_us",
            "ready_us",
        ),
        TraceKind.RESULT: (
            "id",
            "status",
            "error_code",
            "started_us",
            "finished_us",
            "queue_wait_us",
        ),
        TraceKind.APPROVAL: (
            "command_id",
            "class",
            "requested_us",
            "decided_us",
            "decision",
            "by",
        ),
        TraceKind.CHECK: (
            "check_id",
            "assertion_json",
            "kind",
            "started_us",
            "finished_us",
            "verdict",
            "evidence_ref",
        ),
        TraceKind.EVENT: ("at_us", "kind", "detail_json"),
    }
)


def _table_ddl(kind: TraceKind) -> str:
    table = TABLES[kind]
    cols = [c for c in COLUMNS[kind] if c != "run_id"]
    body = ",\n  ".join(
        ['"seq" INTEGER NOT NULL', '"run_id" TEXT NOT NULL']
        + [f'"{c}"' for c in cols]
        + ['"row_json" TEXT NOT NULL']
    )
    unique = ' UNIQUE ("run_id")' if kind is TraceKind.RUN else ""
    pk = "" if unique else ', PRIMARY KEY ("seq")'
    return (
        f'CREATE TABLE IF NOT EXISTS "{table}" (\n  {body}{pk}{"," if unique else ""}{unique}\n);'
    )


#: Statements creating every table and index.
DDL: Final = "\n".join(
    [_table_ddl(k) for k in TABLES]
    + [
        'CREATE INDEX IF NOT EXISTS "commands_id" ON "commands" ("id");',
        'CREATE INDEX IF NOT EXISTS "results_id" ON "results" ("id");',
        'CREATE INDEX IF NOT EXISTS "model_calls_role" ON "model_calls" ("role");',
    ]
)
