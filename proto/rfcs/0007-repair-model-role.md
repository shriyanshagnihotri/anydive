# RFC 0007: `repair` model role

- Status: accepted
- Author: A-6
- Contracts: C-7 (trace_event `ModelRole`)
- Version: 0.1.6
- Kind: additive

## Problem
A-6.9 adds verify-and-repair at done (ADR-0019): when the planner declares a task done, the loop
runs the task's checks first; when one fails or stays unknown, Claude gets the failing checks as
evidence and makes *repair* turns until the checks pass or `[loop] max_repairs` runs out. The
owner asked for each repair turn to be traced with its own role, so the bench and the report can
count how many runs repairs rescued and what they cost. `ModelRole` has `planner`, `gate`,
`easy`, `judge`, `actor` and `voice`; a repair turn can only be written as `planner` today, which
mixes it with ordinary planning turns.

## Change
- `ModelRole` (C-7, `trace_event.schema.json`) gets one value: `repair`: a planner turn made
  after a declared done whose checks did not pass, up to the run's end.
- Nothing else changes. A repair turn is an ordinary `model_call` row (same fields, same cost
  accounting); the checks around it are ordinary `check` rows.

Renumbered from 0005 (A-3's hand-off is 0005, A-7's GateContext is 0006). A-7 may add a `risk`
model role to this RFC; that goes through A-0, so both roles land in one schema change.

## Who is affected
- A-6: the loop writes `repair` once the generated `ModelRole` has it. Until then it writes
  `planner` (the code reads the enum, so no further change is needed when this lands).
- A-1: schema, generated types (Go, Python, Swift), `x-anydive-version`.
- A-8 / A-10: readers that group by role see a new value. Treat unknown roles as planner-like or
  show them as is; the bench's per-role tables gain a row.

## Migration
None. Old readers ignore the value or show it as is; old brains never write it.

## Decision
Accepted under the owner's full delegation and landed in 0.1.6. The `risk` role was never asked
for and is not part of this change.
