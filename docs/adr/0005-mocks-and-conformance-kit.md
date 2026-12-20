# ADR-0005: Mock executor, mock brain, fake screen script and conformance kit

- Status: accepted
- Date: 2026-12-20
- Agent: A-1
- Related: C-1, C-2, C-3, C-4, D-2, D-8, G-0, ADR-0002, ADR-0003

## Context
Every W-1 agent builds against mocks instead of each other (handover, build sequence). The
conformance kit must check any executor against C-1 to C-3, including behaviour that only a
scripted screen can provoke (takeover, screen changes, stalled capture, target failures, slow
commands, dropped connections), and must prove it fails when a rule is broken.

## Decision
- **Fake screen script** (`proto/schemas/testing/fake_screen.schema.json`, type `FakeScreen`,
  generated into all three languages). It sets the display, supported commands and inspect kinds,
  overlay, approval behaviour, per-command timing, readback payloads, and triggers. A trigger fires
  once, on a command id reaching `start` (checks passed, input about to begin) or `finish` (input
  done, result not yet sent), or `after_ms` after `ready`. Actions: `change` (a region),
  `takeover`, `disconnect`, `stall_capture`, `resume_capture`, `delay` and `fail` (the triggering
  command). Script regions are display pixels. Both the mock and A-2's fake target
  (`executor/targets/fake`) read this format, so the kit drives both the same way.
- **Mock executor** (`mocks/executor`, its own Go module, ADR-0003 for its type copy). Serves C-1
  on a loopback address with gorilla/websocket (BSD-2-Clause, D-2), implements ADR-0002 exactly,
  keeps held keys on a process-wide fake device so release on disconnect is observable, and has
  one `--break <rule>` flag per rule it can violate (`--list-breaks`: 23 rules: the five ordering
  rules, every C-3 code, and C-1 envelope, hello, ready, unknown type, frames, readback, result,
  session_busy and stop behaviour).
- **Mock brain** (`mocks/brain/mockbrain`, Python, run in the brain's uv environment). Replays
  YAML scenarios against any executor URL, records every message in and out as JSON lines, and
  checks expectations plus continuous invariants: schema validity of every message, hello first,
  seq and session, frame rate and change-only frames, one result per command in first-seen order,
  readback before result.
- **Conformance kit** (`tests/conformance`). `runner.py` starts a fresh executor per scenario
  from a command template (`{addr}`, `{script}`), or uses a running executor URL (portable
  scenarios only). Every scenario declares `covers:` (the runner fails unless rules 1 to 5 and all
  twelve C-3 codes are covered) and `breaks:` (the mock rules it must catch). `run.sh` with no
  arguments checks generated code, lints and unit-tests the A-1 tooling, runs the kit against the
  mock, then runs it once per break rule with `--expect-break`, which passes only if every
  scenario declaring that rule fails.
- Timing in scenarios is generous (hundreds of milliseconds) and the kit passes repeatedly with 31
  scenarios in parallel; the stale-by-stalled-capture scenario waits 1.7 s because the default
  freshness window is 1.5 s.

## Consequences
A-2 implements the `FakeScreen` format in its fake target and runs
`tests/conformance/run.sh --executor-cmd '<executor> ... {addr} ... {script}'`. A-3 and A-4 run
portable scenarios against a live executor with `--executor-url`. Adding a rule means a scenario
with `covers:`, and if the mock can break it, a `--break` flag listed in that scenario's
`breaks:`.
