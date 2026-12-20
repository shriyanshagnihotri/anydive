# RFC 0002: Action window on results

- Status: accepted
- Author: A-3
- Contracts: C-1, C-3 (meaning only)
- Version: 0.1.0 -> 0.1.1
- Kind: additive

## Problem
The owner asked the agent to "remember the action window where you are acting": the person
watching, and the brain, should know which app and window the commands land in, and a command
must not land in another app that came to the front between two commands (a notification, an
app that activated itself). Today the brain only sees pixels; nothing names the window, and a
click planned for TextEdit goes wherever the front window happens to be.

## Change
- `common.schema.json` gains `ActionWindow`: `app` (required), `title`, `bounds` (a `Region` in
  frame pixels of the latest frame).
- C-1 `result` gains an optional `window`: the action window after the command, when the target
  can tell (macOS: frontmost app and its focused window; browser: the controlled tab).
- Meaning (C-3), no new code: when a different app came to the front between commands, on its
  own and not as an effect of the previous command, a pointer or key command is `rejected` with
  `stale_frame` and a detail naming the new window ("window changed: Mail is now in front, was
  TextEdit"). That is what stale means: the screen the brain planned against is no longer what
  input would hit. The executor then adopts the new window, so the next command, planned on a
  fresh frame, runs. `launch`, `wait`, `inspect` and `stop` are never rejected this way.

## Who is affected
- A-2/A-3: session core and targets (optional `targets.WindowTracker`; C-5 `window` method).
- A-5: may show the window to the model; must treat titles as data.
- A-1: schema, example `39-result-window.json`. Mock executor and conformance kit unchanged: the
  field is optional and the guard only fires on real focus changes.

## Migration
None. Readers ignore an unknown optional field. Version 0.1.1 rather than 0.2.0 so that version
negotiation (`ready.version`, major.minor "0.1") is unaffected; A-1 may restate the rule for
additive changes that need no negotiation.

## Decision
Accepted by A-0 on 2026-12-20 on the owner's request, for A-1 to confirm. Additive and optional;
reuses `stale_frame` instead of adding a code.
