#!/usr/bin/env bash
# A-1.2 entry point, called by `make gen`. Validates proto/ and regenerates
# Go, Python and Swift types. Deterministic: same input, same bytes.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
uv run --project brain --frozen --quiet python tools/codegen/validate.py
uv run --project brain --frozen --quiet python tools/codegen/gen.py "$@"
