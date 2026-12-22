# ADR-0006: C-5 shim protocol messages

- Status: accepted
- Date: 2026-12-20
- Agent: A-3
- Related: C-2, C-3, C-4, C-5, D-7, D-11, DR-6, ADR-0002, ADR-0004; amended by ADR-0022

## Context
C-5 names the methods between the Go macOS target (`executor/targets/macos`) and the Swift helper
(`shims/macos`, binary `anydive-shim`) but not their params or results. Both ends belong to A-3, so
no other agent builds against C-5 directly; the shapes still need one written definition so the two
halves, and whoever resumes A-3, agree. The Swift types live in `ShimKit/C5.swift`, the Go types in
`executor/targets/macos/c5.go`; this ADR is the spec they follow.

## Decision

**Framing.** UTF-8 JSON-RPC 2.0, one object per line (`\n`), on the helper's stdin (Go to Swift)
and stdout (Swift to Go). A line with a top-level `body: N` is followed by N raw bytes (ADR-0022).
Requests carry an integer `id`; notifications carry none. stderr is free
text for humans and never parsed. The helper exits 0 when stdin closes, after releasing all input.
`anydive-shim --version` prints the version; `--request-permissions` shows the macOS prompts and
exits (development aid, never called by the executor).

**Errors.** A failed request returns a JSON-RPC error. `code` is -32700/-32600/-32601/-32602 for
parse, invalid request, unknown method and bad params, and -32000 for a target failure. `data`
always carries `{"code": <C-3 code>, "detail": <string>}`, where the C-3 code is
`permission_missing`, `unsupported` or `target_error` (the codes C-4 lets a target report), or
`takeover` when a human interrupted a running input. Go turns `data` into `*targets.Error`.

**Coordinates.** Every coordinate and size on C-5 is in display points relative to the top-left
of the display named in the message (the C-4 convention; the core maps frame pixels to points,
D-7). The helper adds the display's global origin. Numbers are JSON numbers; fractions are allowed.

**Methods (Go to Swift).**

| Method | Params | Result |
| --- | --- | --- |
| `describe` | none | `{shim_version, protocol: "c5/1", displays: [Display], permissions: Permissions, commands: [C-2 type], inspect_kinds: [kind], frame_formats: [format]}` |
| `capture.start` | `{display?, max_fps, format?, exclude_apps?, exclude_windows?}` | `{display, width, height, scale}` (pixels) |
| `capture.stop` | none | `{}` |
| `input.do` | `{id, display?, type, args, interactive?}` | `{held_keys: [key], detail?}` |
| `cancel` | `{request: <rpc id of an input.do>}` | `{}` |
| `inspect` | `{id, kind, display?, region?, query?, max_nodes?}` | `{kind, payload, truncated}` |
| `overlay.update` | `{display?, label?, strokes?, clear?, approval?, cancel_approval?, action?, marks?}` | `{}` |
| `release_all` | `{keys?: [key]}` | `{released: [key]}` |
| `window` | `{}` | `{pid, app, title?, bounds?, activated_ms_ago?}` (RFC 0002; bounds in global points) |
| `window.activate` | `{pid}` | `{}` (RFC 0011; brings the app to the front and raises its main window, no input events) |

- `Display` is `{id, x, y, width_points, height_points, width_pixels, height_pixels, scale,
  primary}`. `id` is the `CGDirectDisplayID` in decimal, `x`/`y` the global origin in points,
  `scale` pixels per point. Both sizes are sent because Retina displays differ (A-3 brief).
- `Permissions` is `{screen_recording, accessibility, input_monitoring, post_events}`, booleans
  from the preflight calls, which never prompt.
- An absent `display` means the primary display.
- `capture.start` replaces any running capture. `format` is `png` (default, lossless), `raw`
  (top-down BGRA, 8 bits per channel, no padding, base64) or `binary` (the `raw` pixels as the
  message body, ADR-0022). Frames arrive only when the screen content
  changed, never faster than `max_fps`. The helper's own process (overlay windows) is always
  excluded. `exclude_apps` match an app's name or bundle id exactly; `exclude_windows` match a
  window title exactly. Without window exclusions the filter excludes the matching apps (an app
  launched later is added on its launch notification). With window exclusions it becomes an
  include-list of every other app minus the matching windows, so a newly launched app stays
  invisible until the next refresh; it is refreshed every 500 ms and on every app launch, so a
  newly opened window with an excluded title drops out within 500 ms.
- `input.do` takes one C-2 command whose `args` follow C-2 with every coordinate and distance
  in points. It blocks until the input was posted. Types: `move`, `click`, `drag`, `scroll`,
  `press`, `hold`, `release`, `text`, `launch`. `wait`, `stop` and `inspect` are handled by Go.
  Defaults: `move` lasts `duration_ms`, else 100 ms when `interactive` (default true), else 0;
  `click` first moves the pointer (60 ms when interactive, else instantly) if it is elsewhere;
  `drag` lasts `duration_ms`, else 300 ms; positive `dy` scrolls down and positive `dx` right
  (content moves up or left); `text` is typed as Unicode, with `\n` as Return and `\t` as Tab.
  The Go side sends `text` in chunks of at most 32 characters and checks for cancellation between
  chunks (C-2). `held_keys` lists every key held by `hold` after the command. `cancel` aborts a
  running `input.do` between events; the aborted call returns `target_error`, and buttons it
  pressed are released.
- `inspect` kinds: `accessibility` returns `{nodes: [UINode]}` (the C-1 readback payload), `text`
  returns `{text}`, `still` returns `{region, image: {format: "png", data}}` at native pixels and
  with the capture exclusions applied. Tree rules: with a `region`, the window under the region's
  centre, pruned to nodes intersecting the region; without, the focused window of the frontmost
  app. `query.role` matches the AX role exactly, `query.name` is a case-insensitive substring of
  the label; with a query, `nodes` holds the matching subtrees. `max_nodes` defaults to 200 and
  caps the total node count; `truncated` is true when nodes were dropped. `UINode.role` is the AX
  role (`AXButton`), `name` the title, description or label, `value` the value as text, `bounds`
  in points, `states` from the vocabulary `focused`, `disabled`, `secure`, `selected`, `checked`,
  `expanded` (no `disabled` means enabled). A node whose subrole is `AXSecureTextField` gets
  `secure` and never a `value`: the helper does not read the value attribute of such a node at
  all. Kind `dom` is `unsupported`.
- `overlay.update`: `label` replaces the label (empty string hides it), `strokes` are C-1
  strokes in points and replace the previous ones, `clear` hides label, strokes and trail.
  `approval` is `{command_id, summary, timeout_ms, kind?}` and shows an approval card with Allow
  and Deny buttons (also ⌥⏎ and ⌥⌫) and a countdown. `kind: handoff` (RFC 0005) shows a
  "Your turn" card whose answers read Continue and Stop. While a card is shown, human input does not raise `takeover`
  (the human is expected to click), but the stop key still works. A new card replaces the old
  one, which ends deny by `timeout`. `cancel_approval` (a command id) removes that card without
  a notification, for when Go stopped waiting. The pointer trail shows the last second of the
  helper's own pointer moves. `action` (added by ADR-0013) is
  `{kind, points?, button?, count?, dx?, dy?, caption?}` and animates the command about to run.
  `marks` (ADR-0013, UX 3) is a list of `{kind, region?, text?, strokes?}` with `kind` one of
  `point`, `ring`, `arrow`, `label` and `strokes`, `region` in display points. The list replaces
  the marks shown; an empty list or `clear` removes them. The Go target does not send marks yet.
- `release_all` posts key-up for every key the helper holds, for every modifier the system
  reports down, for each extra key in `keys` (Go passes what it believed held before a helper
  restart) and mouse-up for every pressed button. It also aborts a running `input.do`.

**Notifications (Swift to Go).**

| Method | Params |
| --- | --- |
| `frame` | `{display, captured_at_ns, age_ns?, width, height, format, data?}` (`data` base64, absent for `binary`; `age_ns` from capture to sending, ADR-0022; `captured_at_ns` on the helper's monotonic uptime clock, for ordering only) |
| `takeover` | `{kind: "mouse" \| "keyboard"}` |
| `stop_key` | `{}` |
| `approval` | `{command_id, decision: "allow" \| "deny", by: "overlay" \| "timeout"}` |
| `capture_error` | `{code, detail}` when a running capture stops on its own |
| `log` | `{level: "debug" \| "info" \| "warn" \| "error", message}` |

- Synthetic events carry the tag `0x414E5944` ("ANYD") in `eventSourceUserData`; the listen-only
  event tap ignores tagged events, so `takeover` reports only human input (C-4).
- On human input the helper first aborts the running `input.do` and releases every held key and
  button, then sends `takeover`, so the 100 ms budget does not depend on Go. It sends at most one
  `takeover` per second while input continues. Escape pressed twice within one second sends
  `stop_key` (and releases input the same way); stop-key handling never depends on Go or the model.

**Frames and memory (D-11).** Frames exist only in memory on both sides; the helper writes no
image to disk. The executor uses `binary` frames when the helper offers them (ADR-0022); a
shared-memory path can replace the `frame` notification later without changing the methods.

## Consequences
Only A-3 code speaks C-5. Changing it means changing both halves in one pull request and this
ADR. Two points for other agents: C-4 has no channel for approval decisions, so the macOS target
offers `Approvals() <-chan ApprovalDecision` as an extra method and A-2 is asked to add an optional
interface for it; and the scroll sign convention above is an assumption about C-2 that A-1 should
confirm.
