# RFC 0003: Capture follows the action window

- Status: accepted
- Author: A-3
- Contracts: C-1 (meaning only)
- Version: 0.1.1 -> 0.1.2
- Kind: meaning change, no new fields

## Problem
The owner runs two displays: the primary (id 3, 2048x1152 pt @2x at 0,0) and a secondary to its
left (id 5, 2048x1152 pt @1x at x = -2048). TextEdit opened on the secondary display while the
executor captured only the primary, so the brain never saw the window it was typing into. A
bench run spent its whole 120 s budget waiting and inspecting. `ready.capture.display` defaults
to the primary display, and nothing moves capture once a session has started.

## Change
- When `ready.capture.display` is absent, the executor captures the display that holds the
  action window (RFC 0002) at the start, else the primary display.
- After each command, when the action window is now mostly on another display, the executor
  moves capture there. `frame.display`, width, height and scale describe the new display, and
  coordinates in later commands are frame pixels of the new display, as always.
- Frame ids keep counting across the move, so an id is never reused. A command based on a frame
  of the previous display is `rejected` with `stale_frame` (unknown frame), as for any frame the
  executor no longer holds.
- When `ready.capture.display` names a display, capture stays on it for the whole session, as
  before.
- `result.window.bounds` is absent when the window is not on the captured display.

## Who is affected
- A-2/A-3: session core and targets (`targets.Window.Display`).
- A-5: should read `frame.display` and the frame size from each frame rather than the first
  one, and re-plan after `stale_frame`. The current loop already does both.
- A-1: schema description of `ready.capture.display`. No example changes.

## Migration
None for brains that read each frame's size. A brain that needs one fixed display names it in
`ready.capture.display`.

## Decision
Accepted by A-0 on 2026-12-20 on the owner's report ("multiple screens ... missing the
point"), for A-1 to confirm. Version 0.1.2 keeps `ready.version` negotiation at "0.1".
