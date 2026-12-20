# ADR-0004: Where the C-4 and C-6 interface stubs live

- Status: accepted
- Date: 2026-12-20
- Agent: A-1
- Related: C-4, C-6, D-13, A-1.6

## Context
C-4 (Go target interface) and C-6 (Python brain protocols) are owned by A-1 together with A-2 and
A-5. The repo layout gives no path for either, and both must exist before W-1 so agents can build
against them in parallel.

## Decision
- **C-4** lives in `executor/targets/target.go`, package `targets`
  (`github.com/shriyanshagnihotri/anydive/executor/targets`). Targets import it from their own
  subpackages (`executor/targets/macos`, `browser`, `fake`) and call `targets.Register(name, f)`
  in `init`. The interface is verbatim from C-4. Supporting types:
  - `Command` carries the decoded generated args type (`*proto.ClickArgs`, ...) with coordinates
    already mapped by the core from frame pixels to display points (D-7, A-2.6).
  - `Frame` carries a raw `image.Image` of the whole display; the core does change detection,
    scaling and encoding.
  - Targets report C-3 failures as `*targets.Error{Code, Detail}` (`permission_missing`,
    `unsupported`, `target_error`); any other error counts as `target_error`.
  - Readback payloads are the generated `*proto.TreePayload`, `*proto.TextPayload`,
    `*proto.StillPayload`, in display points.
  A-1 wrote the stub; A-2 owns the file from now on, and changes to the interface itself go
  through an RFC.
- **C-6** lives in `brain/anydive/interfaces/`: `protocols.py` (the nine Protocols verbatim, plus
  `ExecutorSession`), `types.py` (frozen dataclasses for the value types; wire shapes reuse the
  generated `anydive.proto` models), `defaults.py` (W-1 defaults: `AllowAllGate`,
  `UnknownOracle`, `ConfiguredRouter`, `JsonLinesTraceSink`). Import everything from
  `anydive.interfaces`. Owned by A-1 with A-5 (CODEOWNERS updated). A-6, A-7, A-8 implement the
  Protocols in their own packages and never edit this one.
- `ExecutorSession` (not spelled out in C-6) has `latest_frame()`, `run(command)` and
  `inspect(args, based_on_frame)`; A-5's executor client implements it.

## Consequences
W-2 agents swap defaults by passing their implementation to the loop; no loop code changes. Type
names in `anydive.interfaces` that clash with generated ones are avoided by importing the
generated trace verdict as `CheckVerdict`.
