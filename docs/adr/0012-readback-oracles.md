# ADR-0012: Readback oracles for the C-10 assertion kinds

- Status: accepted
- Date: 2026-12-20
- Agent: A-8
- Related: D-10, C-2, C-6, C-10, ADR-0006, ADR-0009, ADR-0011

## Context
C-6 `Oracle` judges a run's outcome independently of the planner (D-10). In W-1 the loop used
`UnknownOracle`, so every screen assertion was `unknown` and the bench counted every live run
as failed; R-2 at G-1 could not be measured. C-10 names five assertion kinds but not their
parameters or the evidence each should read.

## Decision
`anydive.verify.ReadbackOracle` is the default oracle of `anydive.loop.run_task`; `oracle=`
still injects another. `AgentLoop` itself keeps `UnknownOracle` as its default.

Rules: an oracle reads only through `inspect` (never input) or a plain file or HTTP read; a
check it cannot evaluate is `unknown`, never `pass`; values of nodes with state `secure` are
never compared. `check` never raises: executor errors, a per-check timeout (20 s) and bad
parameters give `unknown`. `evidence_ref` is `readback:<inspect id>`, `file:<path>` or
`http:<url>`. Inspect kinds are chosen from `hello.capabilities.inspect_kinds`.

| Kind | Parameters | Evidence and verdict |
| --- | --- | --- |
| `text_visible` | `text` | `inspect text`; substring after collapsing whitespace and case. Absent: `fail` (`unknown` if the readback was truncated). Without text readback, the accessibility tree can give `pass` only |
| `element_state` | `selector`, or `role` and/or `name`; `state` | `selector`: `inspect dom` with that selector (an `#id` is re-checked against the node's id). `role`/`name`: `inspect accessibility` (else `dom`) by name, role matched in the brain (`AXButton` = `button`). Missing element: `fail`, except `{visible: false}` passes |
| `url_is` | `url`, `match` | `readback.url` (RFC 0004, addendum below); `unknown` where the target sends none |
| `file_exists` | `path` (absolute), `contains` | Regular file, UTF-8 substring. Missing: `fail`; unreadable or over 16 MiB: `unknown` |
| `http_json` | `url`, `pointer`, `equals` | One GET, http(s) only, no redirects, 5 s, 1 MiB. RFC 6901 pointer, JSON equality (`true` is not `1`). 4xx or missing pointer: `fail`; network error, 3xx, 5xx or non-JSON: `unknown`. Optional host allowlist |

`element_state` state keys: `text` (the node's name, else its descendants' names) and `value`
compare after collapsing whitespace and case (a mismatch against a string cut with `…` is
`unknown`); `visible` (not `offscreen`), `enabled` (not `disabled`), and boolean states. A state
absent from a node is `false` only if that readback reports it: dom: `focused disabled checked
selected required readonly expanded busy invalid secure offscreen`; browser accessibility adds
`modal pressed`; other accessibility (macOS, ADR-0006): `focused disabled secure selected
checked expanded`. Any other key is `unknown`. All keys must pass; any `fail` fails.

**Contract gap: no readback carries the page URL.** The browser's `dom` walks `document.body`,
its `accessibility` root (`RootWebArea`) is named by the title and has no value, `text` is
visible text; macOS and the fake target expose no URL either. The URL the brain launched is not
evidence (the page may navigate or change its hash). So `url_is` is `unknown` on every target
and a task with a `url_is` assertion cannot pass the bench. The smallest additive fix is for A-0
to decide: e.g. the browser's accessibility `RootWebArea` node (and macOS `AXWebArea`) carrying
the document URL as `value`, or a new `url` field on the dom readback. Once one exists, only
`check_url_is` changes.

## Consequences
Live bench runs now get real screen verdicts. The bench needs no change: it already reads
verdicts from check rows and counts `unknown` as a fail. Checks still run only when the planner
declares success (ADR-0009); step verification (A-8.4) is later work. Undo by passing
`oracle=UnknownOracle()`.

## Addendum 2026-12-20 (A-4): the URL gap is closed by RFC 0004
A-0 chose a new optional `url` on the readback body (any inspect kind) over a `value` on the
accessibility root: it needs no particular readback kind, and the brain asks for the smallest
one (`dom` with selector `body` and `max_nodes` 1, else `text`, else `accessibility`). The
browser target sends the top-level frame's URL with its fragment and without user info;
macOS and the fake target send none in 0.1, so `url_is` stays `unknown` there.

`check_url_is`: `match` `exact` (default) or `prefix`; both URLs normalised by lowercasing
scheme and host, dropping a default port (80, 443) and reading an empty path as `/`. Query and
fragment compare as sent. Absent `url`: `unknown`; other `match` values or no `url` parameter:
`unknown`. Live check on the browser bench with Claude Sonnet 5.5, two repeats each:
`form-order-pro` and `table-find-last-item` passed 4/4, `url_is` `pass` in every run.
