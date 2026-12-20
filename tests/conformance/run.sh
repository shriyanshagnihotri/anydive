#!/usr/bin/env bash
# Conformance kit entry point (A-1.5), called by `make conformance`.
#
#   tests/conformance/run.sh
#       Self-check: generated code fresh, lint and unit-test the A-1 tooling, build the mock
#       executor, run every scenario against it, then prove the kit fails against the mock
#       started with each --break rule.
#   tests/conformance/run.sh --executor-cmd 'bin/anydive-executor --target fake --fake-script {script} --addr {addr}'
#   tests/conformance/run.sh --executor-url ws://127.0.0.1:7878/v0/session
#       Run the kit against another executor; extra arguments go to runner.py
#       (-j N, --record-dir DIR, -q, scenario files).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/mocks/brain${PYTHONPATH:+:$PYTHONPATH}"
PY=(uv run --project brain --frozen --quiet)
runner() { "${PY[@]}" python tests/conformance/runner.py "$@"; }

if [[ $# -gt 0 ]]; then
  runner "$@"
  exit $?
fi

echo "== generated code is fresh (all outputs, incl. the mock's copy)"
"${PY[@]}" python tools/codegen/gen.py --check

echo "== lint and unit tests of the A-1 tooling"
test -z "$(gofmt -l mocks/executor)" || { gofmt -l mocks/executor; echo "gofmt: mocks/executor"; exit 1; }
(cd mocks/executor && go vet ./... && go test -race -count=1 ./...)
A1_PY=(tools/codegen mocks/brain tests/conformance)
"${PY[@]}" ruff check "${A1_PY[@]}"
"${PY[@]}" ruff format --check "${A1_PY[@]}"
MYPYPATH="$ROOT/mocks/brain:$ROOT/tools/codegen" "${PY[@]}" mypy --config-file brain/pyproject.toml \
  tools/codegen mocks/brain/mockbrain tests/conformance
"${PY[@]}" pytest -q -p no:cacheprovider --rootdir "$ROOT" -c brain/pyproject.toml mocks/brain/tests

echo "== build the mock executor"
BIN="$(mktemp -d)/mock-executor"
(cd mocks/executor && go build -o "$BIN" .)
MOCK="$BIN --addr {addr} --script {script} --quiet"

echo "== conformance kit against the mock executor"
runner --executor-cmd "$MOCK"

echo "== the kit must fail against the mock with each rule broken"
fail=0
for rule in $("$BIN" --list-breaks | awk '{print $1}'); do
  runner --executor-cmd "$MOCK --break $rule" --expect-break "$rule" || fail=1
done
if [[ $fail -ne 0 ]]; then
  echo "conformance: a deliberately broken mock was NOT caught (see above)"
  exit 1
fi
echo "conformance: ok"
