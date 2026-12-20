"""Generate Go, Python and Swift contract types from proto/ (A-1.2).

Usage:
  python tools/codegen/gen.py            write every output
  python tools/codegen/gen.py --check    fail if any output on disk differs (stale)

Stdlib only, plus the gofmt binary. Deterministic: outputs depend only on proto/.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import emit_go
import emit_py
import emit_swift
import schema_ir

ROOT = Path(__file__).resolve().parents[2]


def gofmt(src: str) -> str:
    out = subprocess.run(["gofmt"], input=src, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise SystemExit(f"gofmt failed on generated Go:\n{out.stderr}")
    return out.stdout


def outputs(ir: schema_ir.IR) -> dict[Path, str]:
    """Every generated file, keyed by repo-relative path."""
    go_types = gofmt(emit_go.types(ir, "proto"))
    go_test = gofmt(emit_go.examples_test(ir, "proto", "../../../proto/examples"))
    files = {
        Path("executor/internal/proto/types.go"): go_types,
        Path("executor/internal/proto/examples_test.go"): go_test,
        Path("brain/anydive/proto/__init__.py"): emit_py.models(ir),
        Path("brain/anydive/proto/test_examples.py"): emit_py.examples_test(ir),
        Path("shims/macos/Sources/Proto/Proto.swift"): emit_swift.types(ir),
        Path("shims/macos/Tests/ProtoTests/ExamplesTests.swift"): emit_swift.examples_test(ir),
    }
    mock = ROOT / "mocks/executor/go.mod"
    if mock.exists():
        # Second copy for the mock executor's own module (Go internal rule, ADR-0003).
        files[Path("mocks/executor/internal/proto/types.go")] = go_types
        files[Path("mocks/executor/internal/proto/examples_test.go")] = gofmt(
            emit_go.examples_test(ir, "proto", "../../../../proto/examples")
        )
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="fail when outputs are stale")
    args = ap.parse_args()
    ir = schema_ir.read(ROOT / "proto")
    stale: list[str] = []
    for rel, content in sorted(outputs(ir).items()):
        path = ROOT / rel
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        if args.check:
            stale.append(str(rel))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"wrote {rel}")
    if stale:
        print("generated code is stale, run 'make gen':", *stale, sep="\n  ", file=sys.stderr)
        return 1
    print(f"codegen {ir.version}: {len(ir.types)} types up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
