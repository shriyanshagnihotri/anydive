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

## UX (addendum, 2026-12-20)
The person watching should never wonder what the agent is doing. The overlay, and the helper
around it, behave as follows on macOS. Every overlay window is excluded from capture, so frames
stay clean. Items marked *planned* are not built yet.

1. **Summon** (built). `⌥Space` opens a small prompt near the pointer, on the display the
   pointer is on. The key is configurable with `--summon-key` (for example `control+shift+k`)
   and can be turned off with `off`. Enter sends the text, and Esc or the key again closes the
   prompt. When no run is active the text starts a task; during a run it is a revision. It
   takes the same path as a spoken instruction (ADR-0014), with `source: text`.
   - The prompt lives in the voice helper, `anydive-shim --voice`, so it needs macOS 26.
   - An active HID tap consumes the key, so neither apps nor the takeover tap see it. Pressing
     it while holding the talk key does nothing.
   - The prompt never activates the helper, so the front app and the action window stay as
     they were. Typing in the prompt during a run is human input, so it pauses the run like
     any key press, and the revision applies when the run resumes.
   - The voice pill shows the sent text marked `New task` or `Revision sent`.
2. **Live presence while running.** The ghost pointer glides to each target; it never jumps.
   A click adds a ripple. A caption beside the pointer names the step, for example
   `Clicking Save`. The action window has a soft cyan outline with its name. All of it stays
   visible while the user talks. It is drawn on the display that holds the action window
   (RFC 0003).
3. **Pointing and labelling** (built, not wired). The overlay can draw marks that do not act,
   so the agent can say "it's here": a point, a glowing ring around a region, an arrow that
   comes from the side with most room and stops at the ring, a text label in a pill above the
   region (below it near the top edge), and freehand strokes. They use the brand cyan glow on
   deep blue.
   - Marks travel as C-5 `overlay.update` `marks` (ADR-0006). Up to 16 are shown, and labels
     are one line of at most 80 characters.
   - Two test harnesses drive them: `anydive-shim --render-marks file.json --out x.png` renders
     offscreen (`TestMarksRenderOffscreen`), and `anydive-shim --draw file.json` shows them on
     screen.
   - Nothing in the session core or the planner sends marks. That needs a contract RFC.
4. **Hand-off and approval cards** (built). The cards are brand deep blue with a cyan rim, at
   the top of the display, and are excluded from capture. Each shows the request, a countdown
   bar and two answers.
   - Approval card: for C-1 `approval.request`. `⌥⏎ Allow`, `⌥⌫ Deny`, `Denied in 12 s`. A
     timeout is a deny (A-7's rule).
   - Hand-off card: for `approval.request` with class `handoff` (RFC 0005). `Your turn`, for
     example `Sign in to your bank, then press ⌥⏎ to continue.`, with `⌥⏎ Continue`, `⌥⌫ Stop`
     and `Waiting for you · 9:58 left`. The loop asks for it through A-7's `hand_off()`, which
     tries this card first and then the terminal; `ExecutorClient.request_handoff(task)` is
     the overlay-only transport. Only an overlay allow continues. Two things start one: the
     planner's `hand_off` tool, and the secrets rule (a command denied as `type_secret` is
     withdrawn and the person enters the secret). It runs between turns, so the person's input
     cannot cancel it, and its wait does not count against the time budget. A stop or no answer
     ends the run as aborted. The agent never types credentials: it hands off.
   - While a card is shown, the person's mouse and keyboard are not a takeover, so they can
     sign in freely. The helper's event tap consumes ⌥⏎ and ⌥⌫ only while a card is shown,
     with Option alone, so no app sees them. The buttons also take clicks.
   - The hand-off uses the approval path rather than takeover and resume. After a takeover the
     loop resumes on its own after a quiet period, which would happen in the middle of a
     sign-in, and nothing on that path lets the person say "done" (RFC 0005).
   - Harness: `anydive-shim --card card.json [--render out.png]`.
5. **Interruptible** (built). When the user takes the mouse or keyboard, on any display, the
   agent stops at once. The label pill shows `Paused, you're driving`, then `Resuming` when the
   run continues. Speaking with the talk key revises the instruction mid-run (ADR-0014).
6. **Onboarding.** `anydive-shim --setup` is one guided flow with one step per permission:
   it opens the System Settings page, detects when the permission is granted, and moves on.
   The only extra step is a single restart.
