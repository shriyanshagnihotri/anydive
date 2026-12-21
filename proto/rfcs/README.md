# Contract RFCs

Every change to a contract under `proto/` goes through a short RFC (D-14). A-1 owns the process and
decides within the session that receives the RFC.

## When an RFC is needed
- Any change to a schema in `proto/schemas/`: a field, a type, an enum value, a rule in a description.
- Any change to the meaning of a message, a status or an error code, even with the schema unchanged.
- Not needed: new examples, typo fixes in descriptions, generator changes that leave the types equal.

## How
1. Copy the template below to `proto/rfcs/NNNN-short-title.md` with the next free number.
2. Open a pull request titled `[A-n] RFC NNNN: <title> (C-n)` containing only the RFC, status `proposed`.
   Agents other than A-1 may open it; A-1 is the reviewer.
3. A-1 decides: `accepted` or `rejected`, with a one-line reason in the Decision section.
   - Additive (new optional field, new enum value a reader may ignore, new message type):
     A-1 accepts it, bumps the minor version in `proto/VERSION` and every `x-anydive-version`.
   - Breaking (removed or renamed field, new required field, changed meaning): needs the owner's
     approval in the PR before acceptance. More than two after G-0 triggers a review (R-4).
4. In the same or a follow-up PR by A-1: update the schemas and examples, run `make gen`, update the
   mock executor and the conformance kit, and record the decision in an ADR if it closes a gap.
5. Downstream agents pick up the new generated types from `main`.

## Template
```markdown
# RFC NNNN: <title>

- Status: proposed | accepted | rejected
- Author: A-n
- Contracts: C-n
- Version: <from> -> <to>
- Kind: additive | breaking

## Problem
## Change
## Who is affected
## Migration
## Decision
```

## Index
| RFC | Title | Status | Version |
| --- | --- | --- | --- |
| [0001](0001-withdraw-announced-command.md) | Withdraw an announced command | accepted | 0.1.0 |
| [0002](0002-action-window-on-results.md) | Action window on results | accepted | 0.1.1 |
| [0003](0003-capture-follows-action-window.md) | Capture follows the action window | accepted | 0.1.2 |
| [0004](0004-page-url-on-readback.md) | Page URL on readback | accepted | 0.1.3 |
| [0005](0005-handoff-approval.md) | Hand-off to the person as an approval with class handoff | accepted | 0.1.4 |
| [0006](0006-gate-context-session.md) | Session and instruction on the gate context | accepted | none (Python interface only) |
| [0007](0007-repair-model-role.md) | `repair` model role | proposed | next patch |
| [0008](0008-form-target-on-dom-readback.md) | Form target on dom readback | accepted | 0.1.5 (attribute keys) |
| [0009](0009-drag-path.md) | Drag along a path | accepted | 0.1.5 |
| [0010](0010-batch-own-changes-not-stale.md) | A batch's own changes do not make it stale; inspect is never stale | accepted | 0.1.5 (meaning only) |
| [0011](0011-keep-action-window-in-front.md) | Keep the action window in front | accepted | none (C-5 method only) |
