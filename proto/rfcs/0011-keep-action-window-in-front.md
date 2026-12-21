# RFC 0011: Keep the action window in front

- Status: accepted
- Author: A-0 (owner request: "why can't you hide and focus, ideally AnyDive should be capable
  enough")
- Contracts: C-5 (new method `window.activate`), C-3 (`stale_frame` detail wording only)
- Version: none. No C-1 to C-3 or C-7 schema changes. C-5 gains one method; a helper without it
  answers "unknown method" and the executor behaves as before.
- Kind: additive

## Problem
RFC 0002 made the executor refuse a pointer or key command when another app came to the front on
its own, and adopt that app, so the next command, planned on a fresh frame, runs there. That keeps
a click from landing in the wrong app, but it also hands the run to whatever app pushed itself
forward.

In the live r1-macos run of 2026-12-21, another app's popup came to the front over TextEdit in
at least 7 of 10 runs. The planners then saw that app instead of the document: they looked for
"File" and "TextEdit" and found nothing, one stopped as "impossible", and the pass rate fell from
10/10 to 6/10. Nothing the person did caused it, and no command asked for it.

## Change
1. **`window.activate {pid}` (C-5).** The macOS helper brings the app to the front and raises its
   main window: accessibility first (`AXFrontmost`, `AXRaise`), then AppKit. It sends no input
   events, so it never counts as human input and never moves the pointer.
2. **Stray switch.** A switch is stray when all of these hold:
   - an action window is known (after the first input command);
   - the app now in front came forward more than 1.5 s (the RFC 0002 settle time) after the last
     command finished, so no command caused it;
   - no command is running;
   - no human input since the last command. After a takeover the person chose the app; the
     executor never pulls focus back from them.
3. **Keeper.** While a session is ready and not paused, the executor checks the front app every
   250 ms. On a stray switch it calls `window.activate` for the action window's app and waits up
   to 1 s for it to come back. The session metrics count it as `focus_restored`.
4. **Before a command.** The RFC 0002 check first tries the same restore. When the app came back:
   - a command with no `based_on_frame`, or one planned on a frame captured before the switch,
     runs;
   - a command planned on a frame that already showed the other app is rejected with
     `stale_frame`, detail "X came to the front on its own and was moved back behind Y; look again
     before acting". The action window stays Y.

   When the app could not be brought back, RFC 0002 applies unchanged: refuse and adopt.

5. **Keys after a click that raised another app** (amendment, 2026-12-21). A click or drag that
   brings another app to the front is its own effect, so RFC 0002 adopts that app. But keys and
   text planned in the same batch were meant for the app the planner saw. A `press`, `hold` or
   `text` of the same batch, with no `based_on_frame` or one captured before the click ended, is
   rejected once with `stale_frame`, detail "the click brought X to the front, was Y; look again
   before typing". The batch halts, the planner looks again, and its next batch runs normally.
   Seen live in G-1: a click meant for a TextEdit document hit a chat window beside it, and the
   text that followed was typed into the chat.

## Who is affected
- Executor core and the macOS target: new optional `targets.WindowActivator`.
- macOS helper: one new C-5 method.
- Browser and scripted targets: none (they do not implement it).
- The brain: none. It sees fewer `stale_frame` rejections and never sees the stray app.

## Migration
None. A helper without `window.activate` returns an error; the executor logs it and keeps the
RFC 0002 behaviour.

## Decision
Accepted under the owner's full delegation.
