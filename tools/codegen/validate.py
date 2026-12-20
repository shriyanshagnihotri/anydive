"""Validate proto/ schemas and examples (A-1.1).

Checks, in order:
  1. every schema file is valid draft 2020-12 and carries x-anydive-version == proto/VERSION;
  2. every example under proto/examples/messages validates against the envelope,
     every example under proto/examples/trace against the trace event;
  3. every example under proto/examples/invalid/ fails validation;
  4. coverage: an example exists for every message type, command type, readback kind,
     trace kind and result error code.

Run: uv run --project brain python tools/codegen/validate.py
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
PROTO = ROOT / "proto"
SCHEMAS = PROTO / "schemas"
EXAMPLES = PROTO / "examples"
BASE = "https://anydive.invalid/proto/"


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def schema_files() -> list[Path]:
    return sorted(SCHEMAS.rglob("*.schema.json"))


def build_registry() -> tuple[Registry, dict[str, Any]]:
    """Load every schema into a referencing registry keyed by its $id."""
    by_id: dict[str, Any] = {}
    for path in schema_files():
        doc = load_json(path)
        by_id[doc["$id"]] = doc
    registry: Registry = Registry().with_resources(
        (sid, Resource.from_contents(doc)) for sid, doc in by_id.items()
    )
    return registry, by_id


def validator(registry: Registry, by_id: dict[str, Any], rel: str) -> Draft202012Validator:
    return Draft202012Validator(by_id[BASE + rel], registry=registry)


def errors_of(v: Draft202012Validator, instance: Any) -> list[str]:
    return [
        f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in v.iter_errors(instance)
    ]


def enum_of(by_id: dict[str, Any], rel: str, name: str) -> list[str]:
    values: list[str] = by_id[BASE + rel]["$defs"][name]["enum"]
    return values


def walk_examples(sub: str) -> Iterator[tuple[Path, Any]]:
    for path in sorted((EXAMPLES / sub).glob("*.json")):
        yield path, load_json(path)


def main() -> int:
    problems: list[str] = []
    version = (PROTO / "VERSION").read_text(encoding="utf-8").strip()

    registry, by_id = build_registry()
    for path in schema_files():
        doc = load_json(path)
        Draft202012Validator.check_schema(doc)
        rel = path.relative_to(SCHEMAS).as_posix()
        if doc.get("$id") != BASE + rel:
            problems.append(f"{rel}: $id must be {BASE + rel}")
        if doc.get("x-anydive-version") != version:
            problems.append(f"{rel}: x-anydive-version must equal proto/VERSION ({version})")

    envelope = validator(registry, by_id, "envelope.schema.json")
    trace = validator(registry, by_id, "c7/trace_event.schema.json")

    seen: dict[str, set[str]] = {k: set() for k in ("type", "command", "readback", "code", "trace")}
    for path, doc in walk_examples("messages"):
        problems += [f"{path.name}: {e}" for e in errors_of(envelope, doc)]
        seen["type"].add(doc["type"])
        body = doc["body"]
        if doc["type"] == "command":
            seen["command"].add(body["type"])
        elif doc["type"] == "readback":
            seen["readback"].add(body["kind"])
        elif doc["type"] == "result" and "error_code" in body:
            seen["code"].add(body["error_code"])
    for path, doc in walk_examples("trace"):
        problems += [f"{path.name}: {e}" for e in errors_of(trace, doc)]
        seen["trace"].add(doc["kind"])
    fake = validator(registry, by_id, "testing/fake_screen.schema.json")
    for path, doc in walk_examples("testing"):
        problems += [f"testing/{path.name}: {e}" for e in errors_of(fake, doc)]
    for path, doc in walk_examples("invalid/messages"):
        if not errors_of(envelope, doc):
            problems.append(f"invalid/{path.name}: validated but must fail")

    wanted = {
        "type": enum_of(by_id, "envelope.schema.json", "MessageType"),
        "command": enum_of(by_id, "c2/args.schema.json", "CommandType"),
        "readback": enum_of(by_id, "common.schema.json", "InspectKind"),
        "trace": enum_of(by_id, "c7/trace_event.schema.json", "TraceKind"),
    }
    for key, values in wanted.items():
        missing = sorted(set(values) - seen[key])
        if missing:
            problems.append(f"no example for {key}: {', '.join(missing)}")

    if problems:
        print("proto validation failed:", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    n = sum(1 for _ in EXAMPLES.rglob("*.json"))
    print(f"proto {version}: {len(schema_files())} schemas, {n} examples ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
