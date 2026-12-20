"""A-8 trace API for A-10: resolve, list, show and redacted JSON-lines export."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest
from a8_trace_fixtures import RUN, SECRET, TYPED, synthetic_run

from anydive.proto import TraceEvent, TraceKind
from anydive.trace import (
    SqliteTraceSink,
    TraceNotFound,
    export_jsonl,
    list_runs,
    load_trace,
    resolve_run,
    show_run,
    write_jsonl,
)


@pytest.fixture
async def home(tmp_path: Path) -> Path:
    sink = SqliteTraceSink.for_run(tmp_path / "runs", RUN)
    for e in synthetic_run():
        await sink.write(e)
    await sink.aclose()
    other = tmp_path / "runs" / "older-run" / "trace.jsonl"
    other.parent.mkdir(parents=True)
    other.write_text(synthetic_run()[0].to_json() + "\n")
    os.utime(other, (1, 1))
    return tmp_path


def test_resolve_by_id_prefix_last_and_path(home: Path) -> None:
    db = home / "runs" / RUN / "trace.db"
    assert resolve_run(RUN, home) == db
    assert resolve_run("r-syn", home) == db
    assert resolve_run("last", home) == db
    assert resolve_run(db.parent, home) == db
    assert resolve_run(str(db), home) == db
    assert resolve_run("older-run", home).name == "trace.jsonl"
    with pytest.raises(TraceNotFound):
        resolve_run("nope", home)
    with pytest.raises(TraceNotFound):
        resolve_run(home / "missing", home)


def test_resolve_reports_ambiguous_prefixes(home: Path, tmp_path: Path) -> None:
    (home / "runs" / "r-synth2").mkdir()
    (home / "runs" / "r-synth2" / "trace.jsonl").write_text("")
    with pytest.raises(TraceNotFound, match="ambiguous"):
        resolve_run("r-syn", home)
    assert resolve_run(RUN, home).name == "trace.db"  # an exact id still wins


def test_home_defaults_to_the_environment(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(home))
    assert resolve_run(RUN) == home / "runs" / RUN / "trace.db"


def test_list_runs_newest_first(home: Path) -> None:
    runs = list_runs(home)
    assert [r.run_id for r in runs] == [RUN, RUN]  # the jsonl run row is also r-synth
    assert runs[0].outcome == "failure" and runs[0].target == "browser"
    assert runs[1].path.endswith("trace.jsonl")
    assert list_runs(home, limit=1)[0].path.endswith("trace.db")
    assert list_runs(home / "empty") == []


def test_show_summarises_without_typed_text(home: Path) -> None:
    s = show_run(RUN, home)
    assert s.outcome == "failure"
    assert s.commands == 5
    assert s.commands_by_type["text"] == 1
    assert s.errors_by_code == {"stale_frame": 1}
    assert (s.approvals_requested, s.approvals_denied) == (1, 1)
    assert [c["verdict"] for c in s.checks] == ["pass", "fail"]
    assert set(s.roles) == {"planner", "easy", "judge"}
    assert s.cost_usd == pytest.approx(0.015)
    assert s.frames == 2 and s.frames_stored == 0
    assert s.duration_ms == pytest.approx(2950.0)
    text = s.to_text()
    dumped = json.dumps(s.to_dict())
    for out in (text, dumped):
        assert TYPED not in out
        assert SECRET not in out
        assert "abc123def456" not in out
    assert "planner" in text and "0.0150 USD" in text
    assert "Fill the order form" not in text  # instruction: length and hash only
    assert "Fill the order form" in show_run(RUN, home, redact=False).to_text()


def test_export_is_redacted_by_default(home: Path) -> None:
    lines = list(export_jsonl(RUN, home))
    blob = "\n".join(lines)
    assert TYPED not in blob
    assert SECRET not in blob
    assert "abc123def456" not in blob
    assert "Fill the order form" not in blob and "Order confirmed" not in blob
    events = [TraceEvent.model_validate_json(line) for line in lines]
    for e in events:
        e.decode_row()  # still valid C-7 rows
    typed = next(e for e in events if e.kind is TraceKind.COMMAND and e.row["type"] == "text")
    assert json.loads(typed.row["args_json"]) == {"text_length": len(TYPED)}
    launch = next(e for e in events if e.kind is TraceKind.COMMAND and e.row["type"] == "launch")
    assert json.loads(launch.row["args_json"])["url"] == "http://127.0.0.1:8000/form?[redacted]"
    # times, ids, tokens and cost are untouched
    calls = [e.row for e in events if e.kind is TraceKind.MODEL_CALL]
    assert calls[0]["input_tokens"] == 1000 and calls[0]["cost_usd"] == 0.012


def test_export_unredacted_on_request(home: Path) -> None:
    blob = "\n".join(export_jsonl(RUN, home, redact=False))
    assert TYPED in blob and SECRET in blob


def test_write_jsonl_to_stream_and_path(home: Path, tmp_path: Path) -> None:
    buf = io.StringIO()
    n = write_jsonl(RUN, buf, home)
    assert n == len(synthetic_run()) - 1  # run row once
    out = tmp_path / "x.jsonl"
    assert write_jsonl(RUN, out, home) == n
    assert load_trace(out).run == load_trace(RUN, home).run
