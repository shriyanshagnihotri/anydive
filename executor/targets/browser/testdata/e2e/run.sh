#!/usr/bin/env bash
# A-4 acceptance over the wire: start a fixture server and the executor with the
# browser target, replay form-fill.yaml with the mock brain, then check the dom
# readback of the confirmation. Loopback only; no internet.
#   executor/targets/browser/testdata/e2e/run.sh [executor-binary] [extra --target-opt ...]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../../../../.." && pwd)"
work="$(mktemp -d)"
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; rm -rf "$work"; }
trap cleanup EXIT

exe="${1:-}"
shift || true
if [[ -z "$exe" ]]; then
  exe="$work/anydive-executor"
  (cd "$root/executor" && go build -o "$exe" ./cmd/anydive-executor)
fi

python3 -m http.server -d "$root/bench/fixtures/web" 8765 --bind 127.0.0.1 >/dev/null 2>&1 &
pids+=($!)
"$exe" --target browser --addr 127.0.0.1:7879 --quiet "$@" &
pids+=($!)
for _ in $(seq 1 100); do
  if (echo >/dev/tcp/127.0.0.1/7879) 2>/dev/null && (echo >/dev/tcp/127.0.0.1/8765) 2>/dev/null; then break; fi
  sleep 0.1
done

cd "$root"
PYTHONPATH="$root/mocks/brain" uv run --project brain --frozen --quiet python -m mockbrain \
  --url ws://127.0.0.1:7879/v0/session --record "$work/run.jsonl" "$here/form-fill.yaml"
uv run --project brain --frozen --quiet python "$here/check.py" "$work/run.jsonl"
