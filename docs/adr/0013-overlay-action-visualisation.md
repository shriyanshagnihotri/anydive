# ADR-0013: Overlay shows each command before it runs

- Status: accepted
- Date: 2026-12-20
- Agent: A-3
- Related: C-1, C-5, DR-6, ADR-0006, ADR-0007, ADR-0010

## Context
In live runs on macOS the person watching saw the real pointer jump and text appear, with no
sign of what the agent was about to do. Brains may send overlay strokes and a label, but few do,
and a brain should not have to: every run should be legible whatever drives it.

## Decision
The session core draws each command itself. In an interactive session (`ready.interactive`,
default true) on a target whose capabilities report `overlay`, the core queues one
`targets.OverlayUpdate{Action: ...}` just before it calls `Do` (once per `text` command, not per
chunk). The update goes through the existing overlay queue with a non-blocking send; a full
queue drops it. The command is never delayed. Headless sessions draw nothing.

`targets.OverlayUpdate` gains an optional `Action *OverlayAction` (additive; targets without it
ignore the field):

| Field | Meaning |
| --- | --- |
| `Kind` | `move`, `click`, `drag`, `scroll` or `key` (press, hold, release, text, launch) |
| `Points` | display points: one for move, click and scroll; `from`, `to` for drag |
| `Button`, `Count` | click only |
| `Dx`, `Dy` | scroll only; positive `Dy` scrolls down |
| `Caption` | short text, for example `Double-click`, `⌘-Click`, `Pressing ⌘S`, `Holding ⇧`, `Scrolling ↓`, `Opening TextEdit` |

Caption rules: typed text is never shown, only its length (`Typing (17 chars)`), whether or not
the field is secure. A URL shows only its host (a query may hold a token). Long names are cut.

C-5 (ADR-0006) gains an optional `action` object on `overlay.update` with the same fields in
snake_case. The macOS helper animates a ghost pointer to the point (about 200 ms, ease out),
a ripple on click, the path on drag, an arrow on scroll, and a caption pill next to the
pointer, in the brand palette. Like the rest of the overlay it is click-through and excluded
from capture. The browser target ignores actions for now.

## Consequences
- Every interactive run is visible without brain changes; a brain's own label and strokes still
  work and are drawn alongside.
- The overlay queue now carries more updates; a slow target loses action drawings first, never
  commands.
- Captions are derived only from command arguments, so they cannot leak screen content.
