# RFC 0004: Page URL on readback

- Status: accepted
- Author: A-4
- Contracts: C-1 (readback), C-4 (targets.Readback); C-5 unchanged
- Version: 0.1.2 -> 0.1.3
- Kind: additive

## Problem
`url_is` (C-10) is always `unknown` because no readback carries the page URL (ADR-0012). The
browser's `dom` walks `document.body`, its `accessibility` root is named by the title, `text` is
visible text. A screenshot judge cannot decide it either: headless frames show no address bar
(ADR-0015). So the bench tasks `form-order-pro` and `table-find-last-item` can never pass. The
URL the brain launched is not evidence: pages navigate and rewrite their URL (`form.html` sets
`#confirmed`, `table.html` sets `?page=N` with `history.replaceState`).

## Change
- `readback` body gets an optional `url` (string, non-empty): the URL of the target's top-level
  document when the readback was taken. It may be sent on every inspect kind; it does not depend
  on `query`, `region` or `max_nodes`.
- Normalisation, done by the target:
  - The fragment is **kept**. Pages mark state with it (`form.html#confirmed`) and C-10 tasks
    assert on it; a brain that wants to ignore it can strip it.
  - A user name and password are **dropped** (`https://a:b@h/` -> `https://h/`), so credentials
    never reach the brain or the trace. A URL the target cannot parse is not sent.
  - Otherwise the browser's own serialisation is sent as is (no re-encoding, no case changes).
- Browser target: the top-level frame's URL plus fragment from the DevTools frame tree
  (`Page.getFrameTree`), not from page script, so a page cannot spoof it. Iframes never set it.
- macOS target: absent in 0.1. A later RFC may fill it from a browser's `AXWebArea` URL
  attribute when the action window is a web browser; C-5 is unchanged here.
- Fake target and mock executor: `FakeScreen.url` (testing schema) is sent on every readback,
  so the conformance kit can check the field (`c1-readback-url`, mock break `no_readback_url`).
- `targets.Readback` (C-4, Go) gets a `URL string`; the core copies it to the message.

## Who is affected
- A-4: browser target fills it (this PR).
- A-8: `check_url_is` evaluates `url_is` from it: `exact` (default) or `prefix` per the bench
  schema, after lowercasing scheme and host, dropping a default port and reading an empty path
  as `/`. Query and fragment compare as sent. Absent `url`: `unknown`, never `pass` (D-10).
- A-1: schema, example `40-readback-url.json`, generated types (Go, Python, Swift), mock
  executor, conformance scenario.
- A-3 (macOS), A-2 (fake): no change needed; an absent field is valid.

## Migration
None. Old brains ignore the field; old executors never send it and `url_is` stays `unknown` with
them, as before.

## Decision
Accepted by A-0 on 2026-12-20 for A-1 to confirm: additive, closes the ADR-0012 gap that A-6 and
A-8 reported. Version 0.1.3 keeps `ready.version` negotiation at "0.1".
