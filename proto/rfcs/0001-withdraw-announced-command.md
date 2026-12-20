# RFC 0001: Withdraw an announced command

- Status: accepted
- Author: A-1
- Contracts: C-1, C-2, C-3
- Version: draft 0 (prose) -> 0.1.0
- Kind: additive

## Problem
C-1 rule 1 lets the brain send a command as `announced` to reserve its queue place while the
planner still streams its arguments (DR-2: each call is forwarded the moment it is complete). The
safety gate (C-8) can only review a command once its arguments are complete. When the gate denies
or asks and the human denies, the brain has no way to drop the announced command: it would sit at
the head of the queue and block every later command (D-8) until its deadline. The only escape in
the prose contract is raising the revision, which also drops unrelated work and cancels the model
stream.

## Change
- C-2: `state` gains a third value, `withdrawn`. The brain sends the `command` message again with
  the same `id` and `state: withdrawn` (args not needed).
- C-3: new error code `withdrawn`, status `rejected`.
- Semantics: the executor answers with `rejected`/`withdrawn` in queue order. Like any rejection
  it halts the batch (C-1 rule 3), so later commands of the denied batch are `skipped`/
  `batch_halted`. Withdrawing an id that is already ready, running or finished is a
  `duplicate_id` (ADR-0002).

## Who is affected
- A-2: one more state in the queue. A-5: sends `withdrawn` when the gate denies an announced call.
- A-8: one more error code in traces. A-1: schema, mock executor and a conformance scenario.

## Migration
None. The change is part of the first machine-readable version, 0.1.0. Executors that predate it
do not exist.

## Decision
Accepted by A-1 on 2026-12-20. Additive, closes a real deadlock in the prose contract, and keeps
batch semantics unchanged. Encoded in `proto/schemas/c2/args.schema.json` (`CommandState`),
`proto/schemas/c3/codes.schema.json` (`ResultErrorCode`), examples `19-command-withdrawn.json` and
`37-result-withdrawn.json`.
