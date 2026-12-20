"""Task format, suites and placeholder expansion."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml

from anydive_bench.tasks import (
    BENCH_DIR,
    TaskError,
    expand,
    load_suite,
    load_task_file,
    resolve_suite,
    validate_task_file,
)

MINIMAL = {
    "id": "demo-task",
    "group": "easy",
    "target": "browser",
    "instruction": "do it",
    "start_url": "{base_url}/x.html",
    "assertions": [{"kind": "text_visible", "text": "ok"}],
    "time_limit_s": 10,
}


def _write(tmp_path: Path, tasks: list[dict[str, object]], name: str = "t.yaml") -> Path:
    p = tmp_path / name
    p.write_text(yaml.safe_dump({"tasks": tasks}), encoding="utf-8")
    return p


def test_minimal_task_loads(tmp_path: Path) -> None:
    [t] = load_task_file(_write(tmp_path, [MINIMAL]))
    assert t.id == "demo-task" and t.time_limit_s == 10.0 and t.setup == ()


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"group": "hard"}, "group"),
        ({"assertions": []}, "assertions"),
        ({"assertions": [{"kind": "text_visible"}]}, "text"),
        ({"assertions": [{"kind": "http_json", "url": "u"}]}, "pointer"),
        ({"assertions": [{"kind": "element_state", "state": {"checked": True}}]}, "assertions"),
        ({"setup": [{"write_file": {"path": "a"}}]}, "content"),
        (
            {"setup": [{"write_file": {"path": "a", "content": ""}, "remove": {"path": "a"}}]},
            "setup",
        ),
        ({"id": "X"}, "id"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_schema_rejects(tmp_path: Path, change: dict[str, object], fragment: str) -> None:
    with pytest.raises(TaskError, match=fragment):
        load_task_file(_write(tmp_path, [{**MINIMAL, **change}]))


def test_browser_task_needs_start_url(tmp_path: Path) -> None:
    bad = {k: v for k, v in MINIMAL.items() if k != "start_url"}
    with pytest.raises(TaskError, match="start_url"):
        load_task_file(_write(tmp_path, [bad]))


def test_fault_must_point_into_plan(tmp_path: Path) -> None:
    mock = {
        "plan": [{"commands": [{"type": "click"}]}],
        "faults": [{"batch": 0, "command": 3, "op": "fail"}],
    }
    with pytest.raises(TaskError, match="fault"):
        load_task_file(_write(tmp_path, [{**MINIMAL, "mock": mock}]))


def test_validate_reports_paths() -> None:
    errors = validate_task_file({"tasks": [{**MINIMAL, "time_limit_s": -1}]})
    assert errors and errors[0].startswith("tasks/0/time_limit_s")


def test_suite_selection_and_duplicates(tmp_path: Path) -> None:
    other = {**MINIMAL, "id": "other-task", "group": "recovery"}
    _write(tmp_path, [MINIMAL, other], "tasks.yaml")
    suite = tmp_path / "s.yaml"
    suite.write_text("name: s\nfiles: [tasks.yaml]\ninclude: ['group:recovery']\nrepeats: 2\n")
    s = load_suite(suite, bench_dir=tmp_path)
    assert [t.id for t in s.tasks] == ["other-task"] and s.repeats == 2
    _write(tmp_path, [MINIMAL], "dup.yaml")
    suite.write_text("name: s\nfiles: ['*.yaml']\n")
    with pytest.raises(TaskError):
        load_suite(suite, bench_dir=tmp_path)


def test_suite_unknown_task(tmp_path: Path) -> None:
    _write(tmp_path, [MINIMAL], "tasks.yaml")
    suite = tmp_path / "s.yaml"
    suite.write_text("name: s\nfiles: [tasks.yaml]\ninclude: [nope]\n")
    with pytest.raises(TaskError, match="nope"):
        load_suite(suite, bench_dir=tmp_path)


def test_expand_only_known_placeholders() -> None:
    got = expand({"a": ["{tmp}/f", "{x} {run_id}"], "b": 3}, {"tmp": "/t", "run_id": "r1"})
    assert got == {"a": ["/t/f", "{x} r1"], "b": 3}


def test_repo_suite_shape() -> None:
    full = load_suite(resolve_suite("full"))
    groups = Counter(t.group for t in full.tasks)
    assert len(full.tasks) == 28
    assert set(groups) == {"easy", "multi_step", "recovery", "ambiguous"}
    assert min(groups.values()) >= 5
    assert all(t.mock is not None for t in full.tasks), "every task needs a mock plan for CI"
    smoke = load_suite(resolve_suite("smoke"))
    assert len(smoke.tasks) == 5
    assert {t.group for t in smoke.tasks} == {"easy", "multi_step", "recovery", "ambiguous"}
    assert len(load_suite(resolve_suite("heldout")).tasks) == 5
    assert len(load_suite(resolve_suite("calibration")).tasks) == 1


def test_heldout_ids_do_not_overlap_visible() -> None:
    visible = {t.id for t in load_suite(resolve_suite("full")).tasks}
    held = {t.id for t in load_suite(resolve_suite("heldout")).tasks}
    assert not visible & held


def test_resolve_suite_unknown() -> None:
    with pytest.raises(TaskError):
        resolve_suite("does-not-exist")
    assert resolve_suite(str(BENCH_DIR / "suites" / "smoke.yaml")).name == "smoke.yaml"


def test_drawing_suite_and_canvas_fixture() -> None:
    # A-6.11: the drawing task stays out of "full"; its fixture is self-written and offline.
    drawing = load_suite(resolve_suite("drawing"))
    assert [t.id for t in drawing.tasks] == ["canvas-landscape-house"]
    task = drawing.tasks[0]
    assert task.mock is not None
    assert "rubric" in (BENCH_DIR / "tasks" / "drawing.yaml").read_text()
    assert task.id not in {t.id for t in load_suite(resolve_suite("full")).tasks}
    page = (BENCH_DIR / "fixtures" / "web" / "canvas.html").read_text()
    for name in ('aria-label="Stroke"', 'aria-label="Background"', 'aria-label="Undo"'):
        assert name in page
    assert "http://" not in page and "https://" not in page
