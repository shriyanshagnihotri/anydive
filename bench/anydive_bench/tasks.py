"""Bench task format (A-9.2): loading, validation, suites and placeholder expansion.

A task file is YAML validated against ``schema/task.schema.json``. A suite file names task files
(globs relative to the bench directory) and selects tasks by id or ``group:<name>``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema
import yaml

BENCH_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "task.schema.json"
GROUPS = ("easy", "multi_step", "recovery", "ambiguous", "calibration")
PLACEHOLDERS = ("tmp", "base_url", "run_id")


class TaskError(ValueError):
    """A task or suite file is invalid."""


@dataclass(frozen=True, slots=True)
class Task:
    """One bench task. Dict-shaped parts keep the validated YAML as read."""

    id: str
    group: str
    target: str
    instruction: str
    assertions: tuple[Mapping[str, Any], ...]
    time_limit_s: float
    title: str = ""
    start_url: str | None = None
    setup: tuple[Mapping[str, Any], ...] = ()
    teardown: tuple[Mapping[str, Any], ...] = ()
    max_steps: int | None = None
    calibration: str | None = None
    mock: Mapping[str, Any] | None = None
    source: str = ""

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any], source: str = "") -> Task:
        """Build from one validated task mapping."""
        return cls(
            id=raw["id"],
            group=raw["group"],
            target=raw["target"],
            instruction=raw["instruction"],
            assertions=tuple(raw["assertions"]),
            time_limit_s=float(raw["time_limit_s"]),
            title=raw.get("title", ""),
            start_url=raw.get("start_url"),
            setup=tuple(raw.get("setup", ())),
            teardown=tuple(raw.get("teardown", ())),
            max_steps=raw.get("max_steps"),
            calibration=raw.get("calibration"),
            mock=raw.get("mock"),
            source=source,
        )


@dataclass(frozen=True, slots=True)
class Suite:
    """A named selection of tasks with a default repeat count."""

    name: str
    tasks: tuple[Task, ...]
    repeats: int = 1
    description: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)


@cache
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def validate_task_file(data: Any) -> list[str]:
    """Return schema errors for one parsed task file, each with its JSON path."""
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errors]


def load_task_file(path: Path) -> list[Task]:
    """Load and validate one YAML task file."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise TaskError(f"{path}: not valid YAML: {exc}") from exc
    problems = validate_task_file(data)
    if problems:
        raise TaskError(f"{path}: " + "; ".join(problems))
    tasks = [Task.from_dict(t, source=str(path)) for t in data["tasks"]]
    for t in tasks:
        _check_semantics(t, path)
    return tasks


def _check_semantics(task: Task, path: Path) -> None:
    """Rules the schema cannot express."""
    if task.target == "browser" and not task.start_url:
        raise TaskError(f"{path}: {task.id}: browser tasks need start_url")
    if task.group == "calibration" and not task.calibration:
        raise TaskError(f"{path}: {task.id}: calibration tasks need a calibration layout")
    if task.mock is not None:
        plan = task.mock["plan"]
        for f in task.mock.get("faults", ()):
            if f["batch"] >= len(plan) or f["command"] >= len(plan[f["batch"]]["commands"]):
                raise TaskError(f"{path}: {task.id}: fault points past the plan: {f}")


def load_tasks(paths: Sequence[Path]) -> list[Task]:
    """Load several task files; ids must be unique across them."""
    seen: dict[str, str] = {}
    out: list[Task] = []
    for p in paths:
        for t in load_task_file(p):
            if t.id in seen:
                raise TaskError(f"duplicate task id {t.id} in {p} and {seen[t.id]}")
            seen[t.id] = str(p)
            out.append(t)
    return out


def _select(tasks: Sequence[Task], selectors: Sequence[str]) -> list[Task]:
    by_id = {t.id: t for t in tasks}
    picked: dict[str, Task] = {}
    for sel in selectors:
        if sel == "*":
            picked.update(by_id)
        elif sel.startswith("group:"):
            group = sel.removeprefix("group:")
            if group not in GROUPS:
                raise TaskError(f"unknown group {group}")
            picked.update({t.id: t for t in tasks if t.group == group})
        elif sel in by_id:
            picked[sel] = by_id[sel]
        else:
            raise TaskError(f"suite selects unknown task {sel}")
    return [t for t in tasks if t.id in picked]


def load_suite(path: Path, bench_dir: Path = BENCH_DIR) -> Suite:
    """Load a suite file. ``files`` are globs relative to ``bench_dir``."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "files" not in raw:
        raise TaskError(f"{path}: a suite needs name and files")
    files: list[Path] = []
    for pattern in raw["files"]:
        matched = sorted(bench_dir.glob(pattern))
        if not matched:
            raise TaskError(f"{path}: no task file matches {pattern}")
        files.extend(matched)
    tasks = _select(load_tasks(files), raw.get("include", ["*"]))
    excluded = set(raw.get("exclude", ()))
    tasks = [t for t in tasks if t.id not in excluded and f"group:{t.group}" not in excluded]
    if not tasks:
        raise TaskError(f"{path}: suite selects no tasks")
    repeats = int(raw.get("repeats", 1))
    if repeats < 1:
        raise TaskError(f"{path}: repeats must be at least 1")
    known = {"name", "files", "include", "exclude", "repeats", "description"}
    return Suite(
        name=str(raw.get("name", path.stem)),
        tasks=tuple(tasks),
        repeats=repeats,
        description=str(raw.get("description", "")),
        extra={k: v for k, v in raw.items() if k not in known},
    )


def resolve_suite(name_or_path: str, bench_dir: Path = BENCH_DIR) -> Path:
    """Accept a suite name (``smoke``) or a path to a suite file."""
    p = Path(name_or_path)
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p
    candidate = bench_dir / "suites" / f"{name_or_path}.yaml"
    if candidate.exists():
        return candidate
    raise TaskError(f"no suite named {name_or_path}")


def expand(value: Any, values: Mapping[str, str]) -> Any:
    """Replace ``{tmp}``, ``{base_url}`` and ``{run_id}`` in every string and key, recursively.

    Only these names are replaced, so other braces (JSON, CSS) pass through untouched.
    """
    if isinstance(value, str):
        out = value
        for name in PLACEHOLDERS:
            if name in values:
                out = out.replace("{" + name + "}", values[name])
        return out
    if isinstance(value, Mapping):
        return {expand(k, values): expand(v, values) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [expand(v, values) for v in value]
    return value
