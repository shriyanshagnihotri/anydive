# RFC 0006: Session and instruction on the gate context

- Status: accepted
- Author: A-7
- Contracts: C-6 (`GateContext`); C-1, C-2, C-7 and every schema under `proto/schemas/` unchanged
- Version: 0.1.3 -> 0.1.3 (Python interface only; no schema or generated type changes)
- Kind: additive

## Problem
C-8 says action classes come "from rules first (target app, URL, element role and label from
readback, key combination)". A `click` carries only `x` and `y`, and `GateContext` holds only the
readbacks of the previous turn, which are usually absent or stale. So the policy engine cannot
see the element it is about to click (a "Pay now" button, a link off the allow list, a password
field about to receive `text`). The risk check (A-7.3) also needs the task's instruction to judge
whether an action strays from it.

## Change
`anydive.interfaces.GateContext` gets two optional fields, both with defaults:

- `session: ExecutorSession | None = None` — the live C-6 session. A gate may call
  `session.inspect(...)` only (never `run`), so it reads the target without changing it. The loop
  passes its executor client.
- `instruction: str = ""` — the current instruction text of the run, the person's own words.
  Screen text never reaches this field.

## Who is affected
- A-7: `PolicyGate` probes the element under the pointer and the focused field through
  `session.inspect` (`dom`, else `accessibility`, no region, so no freshness rejection).
- A-5/A-6: `AgentLoop._review` fills both fields (two lines).
- Other gates (`AllowAllGate`, test gates) ignore them.

## Migration
None. Existing constructors keep working; the fields default to absent.

## Decision

## Decision
Accepted by A-0 on 2026-12-21 under the owner's delegated authority: the implementation is merged and covered by tests and conformance.
