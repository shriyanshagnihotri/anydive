#!/usr/bin/env bash
# Fill and submit a web form in a headless browser, unattended, and check the result.
# Needs: `make build`, `uv tool install --editable ./brain`, and ANTHROPIC_API_KEY in the
# environment or in ENV_FILE (default ~/.anydive/env). Spends a few US cents (capped at 0.50).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$REPO/examples/web-form"
ENV_FILE="${ENV_FILE:-$HOME/.anydive/env}"
PORT="${PORT:-8765}"
BASE="http://127.0.0.1:$PORT"

# Serve the synthetic fixture pages on loopback for the length of the run.
python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$REPO/bench/fixtures/web" \
  >/dev/null 2>&1 &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -fsS -o /dev/null "$BASE/form.html" 2>/dev/null && break; sleep 0.1; done

# Start a headless browser executor unless one is already running.
anydive executor status --target browser >/dev/null 2>&1 || anydive executor start --target browser

anydive --env-file "$ENV_FILE" run --target browser \
  --policy "$HERE/policy.yaml" --approve none --max-cost 0.50 \
  --start-url "$BASE/form.html" \
  --assert 'text_visible:Order confirmed' \
  --assert 'element_state:{"selector": "#summary-plan", "state": {"text": "Pro"}}' \
  --assert 'element_state:{"selector": "#summary-quantity", "state": {"text": "3"}}' \
  --assert "url_is:$BASE/form.html#confirmed" \
  "Order 3 Pro seats for Ana Lima, email ana.lima@example.test, contact by phone. Accept the terms and submit the order."
