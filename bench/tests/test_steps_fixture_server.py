"""Fixture server, setup/teardown steps and local assertion checks."""

from __future__ import annotations

import asyncio
import json
import re
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from anydive_bench import steps
from anydive_bench.fixture_server import WEB_DIR, FixtureServer, StateStore
from anydive_bench.steps import StepError, check_local, http, json_pointer, run_step
from anydive_bench.tasks import load_suite, resolve_suite


@pytest.fixture
def server() -> Iterator[FixtureServer]:
    with FixtureServer() as fx:
        yield fx


def test_state_store_put_get_delete() -> None:
    s = StateStore()
    s.put("r1", "k", {"a": 1})
    s.put("r1", "j", 2)
    assert s.get("r1", "k") == {"a": 1}
    s.delete("r1", "k")
    assert s.get("r1", "k") is None
    assert s.get("r1", "j") == 2
    s.delete("r1")
    assert s.get("r1", "j") is None


def test_server_serves_pages_and_state(server: FixtureServer) -> None:
    assert server.base_url.startswith("http://127.0.0.1:")
    with urllib.request.urlopen(f"{server.base_url}/todo.html", timeout=5) as resp:
        assert resp.status == 200
        assert resp.headers["Cache-Control"] == "no-store"
    status, _ = http("GET", f"{server.base_url}/api/state/run-1/todo")
    assert status == 404
    status, _ = http("POST", f"{server.base_url}/api/state/run-1/todo", {"count": 3})
    assert status == 200
    status, body = http("GET", f"{server.base_url}/api/state/run-1/todo")
    assert (status, body) == (200, {"count": 3})
    status, _ = http("DELETE", f"{server.base_url}/api/state/run-1")
    assert status == 200
    assert http("GET", f"{server.base_url}/api/state/run-1/todo")[0] == 404


def test_server_rejects_bad_state_paths(server: FixtureServer) -> None:
    status, _ = http("POST", f"{server.base_url}/api/state/bad%21id/x", {"a": 1})
    assert status == 404


def test_http_refuses_non_loopback() -> None:
    with pytest.raises(StepError):
        http("GET", "http://example.com/api")
    with pytest.raises(StepError):
        http("GET", "file:///etc/hosts")


async def test_steps_write_remove_and_skip_commands(tmp_path: Path) -> None:
    f = tmp_path / "sub" / "a.txt"
    await run_step({"write_file": {"path": str(f), "content": "hi"}}, allow_commands=False)
    assert f.read_text() == "hi"
    assert check_local({"kind": "file_exists", "path": str(f), "contains": "hi"}).verdict == "pass"
    assert check_local({"kind": "file_exists", "path": str(f), "contains": "no"}).verdict == "fail"
    await run_step({"remove": {"path": str(f)}}, allow_commands=False)
    assert not f.exists()
    assert check_local({"kind": "file_exists", "path": str(f)}).verdict == "fail"
    assert await run_step({"command": ["false"]}, allow_commands=False) == "skipped command"
    with pytest.raises(StepError):
        await run_step({"command": ["false"]}, allow_commands=True)


async def test_a_command_that_hangs_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(steps, "COMMAND_TIMEOUT_S", 0.2)
    late = tmp_path / "late"
    with pytest.raises(StepError, match="did not finish"):
        await run_step({"command": ["sh", "-c", f"sleep 1; touch '{late}'"]}, allow_commands=True)
    await asyncio.sleep(1.2)
    assert not late.exists()  # it can't act later, during the next run


async def test_close_documents_runs_only_on_a_live_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    async def fake(argv: list[str]) -> str:
        ran.append(argv)
        return "ran osascript"

    monkeypatch.setattr(steps, "_run_command", fake)
    step = {"close_documents": "TextEdit"}
    assert await run_step(step, allow_commands=False) == "skipped close_documents"
    assert ran == []
    await run_step(step, allow_commands=True)
    assert ran == [["osascript", "-e", steps.CLOSE_DOCUMENTS, "TextEdit"]]


async def test_http_step_and_json_check(server: FixtureServer) -> None:
    url = f"{server.base_url}/api/state/r2/clicks"
    await run_step(
        {"http": {"method": "POST", "url": url, "json": {"clicks": 12}}}, allow_commands=False
    )
    ok = check_local({"kind": "http_json", "url": url, "pointer": "/clicks", "equals": 12})
    assert ok.verdict == "pass"
    bad = check_local({"kind": "http_json", "url": url, "pointer": "/clicks", "equals": 11})
    assert (bad.verdict, bad.detail) == ("fail", "got 12")
    missing = check_local({"kind": "http_json", "url": url, "pointer": "/x", "equals": 1})
    assert missing.verdict == "fail"
    # deleting an absent key during teardown is fine
    await run_step(
        {"http": {"method": "DELETE", "url": f"{server.base_url}/api/state/zz"}},
        allow_commands=False,
    )


def test_json_pointer() -> None:
    doc = {"a": [{"b/c": 1}, {"~d": 2}]}
    assert json_pointer(doc, "/a/0/b~1c") == 1
    assert json_pointer(doc, "/a/1/~0d") == 2
    assert json_pointer(doc, "") == doc
    with pytest.raises(KeyError):
        json_pointer(doc, "/a/5")


def test_every_browser_task_has_its_page() -> None:
    for name in ("full", "heldout", "calibration"):
        for task in load_suite(resolve_suite(name)).tasks:
            if task.target != "browser":
                continue
            assert task.start_url is not None
            page = re.sub(r"^\{base_url\}/", "", task.start_url).split("?")[0]
            assert (WEB_DIR / page).is_file(), f"{task.id}: {page} missing"


def test_calibration_page_reads_layout() -> None:
    layout = json.loads((WEB_DIR / "calibration.json").read_text())
    assert len(layout["targets"]) == 12
    assert "calibration.json" in (WEB_DIR / "calibration.html").read_text()
