// Shared helpers for the A-9 bench pages. Synthetic content only; talks to the bench fixture
// server on the same origin (POST /api/state/<run>/<key>). Without ?run= nothing is sent.
"use strict";
const benchParams = new URLSearchParams(location.search);
const benchRun = benchParams.get("run");
function benchSave(key, value) {
  if (!benchRun) return Promise.resolve();
  return fetch(`/api/state/${encodeURIComponent(benchRun)}/${key}`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(value),
  });
}
function benchStatus(text) {
  const el = document.getElementById("status");
  if (el) el.textContent = text;
}
