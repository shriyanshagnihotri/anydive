#!/usr/bin/env bash
# Runs the conformance kit (A-1.5) against the real executor and the
# scripted fake target (A-2). Builds the binary into a temp dir first.
# Extra arguments go to the kit runner (e.g. -q, -j 4, scenario paths).
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
bin="$(mktemp -d)"
trap 'rm -rf "$bin"' EXIT
(cd "$root/executor" && go build -o "$bin/anydive-executor" ./cmd/anydive-executor)
exec "$root/tests/conformance/run.sh" \
  --executor-cmd "$bin/anydive-executor --target fake --addr {addr} --fake-script {script} --quiet" "$@"
