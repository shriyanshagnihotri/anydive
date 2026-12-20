# ADR-0007: Optional target interfaces, target registration and capture cadence

- Status: accepted
- Date: 2026-12-20
- Agent: A-2
- Related: C-1, C-4, D-6, D-7, ADR-0002, ADR-0004, ADR-0005, A-2.8

## Context
C-4 fixes the `Target` interface. Three things the core needs have no method on it:
- a human decision for `approval.request` (C-1): `Overlay` can show the card but cannot return
  an answer;
- the fake target's scripted triggers fire when a command *starts* or *finishes*
  (ADR-0005), including `wait` and `stop`, which the core performs itself;
- the fake script can drop the brain's connection (`disconnect`), which a target cannot reach.

Targets also need to know how the core consumes capture so freshness works (ADR-0002).

## Decision
`Target` is unchanged. `executor/targets/target.go` adds three **optional** interfaces that the
core detects with a type assertion:

| Interface | Method | Without it |
| --- | --- | --- |
| `Approver` | `Approve(ctx, ApprovalCard) (ApprovalDecision, error)`; ctx ends at the card's deadline | With an overlay: the card is shown and the request ends deny by `timeout`. Without an overlay the core answers deny by `unavailable` at once and never asks |
| `PhaseObserver` | `CommandPhase(ctx, id, PhaseStart or PhaseFinish) error` for every command; an error at start fails the command like `Do` | Nothing happens |
| `ConnectionDropper` | `DropConnection() <-chan struct{}` | Nothing happens |

Real targets implement `Approver` when they have an approval card (A-3). `PhaseObserver` and
`ConnectionDropper` exist for scripted targets (`executor/targets/fake`).

Division of work between core and target, written on `Target`:
- The core performs `wait` (including `until_change`, from its own change detection) and `stop`
  itself; `Do` never sees them. `text` reaches `Do` in chunks of at most 32 characters, so the
  core can interrupt between chunks on a new revision (C-2).
- Capture: deliver frames at about the requested rate **even when the screen is idle** (repeat the
  last image), and optionally at once on a change. The core asks for
  `max(ready.capture.max_fps, --capture-fps)` (default 10). A gap longer than the freshness window
  (1500 ms) counts as stalled capture, and coordinate commands are then `stale_frame`. Delivered
  images must not be modified; `*image.RGBA` and `*image.NRGBA` are the fast paths.

Registration: each target package calls `targets.Register(name, factory)` in `init`.
`executor/cmd/anydive-executor/targets.go` blank-imports every target package; A-3 and A-4 each
add one line there. Factory options come from `--target-opt key=value` (repeatable); the fake
target reads `script`, also settable as `--fake-script`.

## Consequences
A-3 and A-4 build against an unchanged `Target`; A-3 adds `Approve` to show decisions from its
approval card. Adding a method to `Target` itself still needs an RFC (D-14). An optional
interface can be promoted into `Target` later without changing any caller.
