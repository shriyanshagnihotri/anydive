# macOS target

Draft by A-3 for A-11. The macOS target lets the AnyDive executor see and operate a Mac. It has
two parts:

- `anydive-shim`, a small Swift helper (`shims/macos`) that captures the screen with
  ScreenCaptureKit, posts mouse and keyboard input with Quartz events, reads the accessibility
  tree, watches for human input and the stop key, and draws the overlay.
- The Go target `macos` (`executor/targets/macos`), which starts the helper, restarts it if it
  crashes, and translates between the executor and the helper (ADR-0006).

Requires macOS 14 or later.

## Build

```bash
make build                      # bin/anydive-executor and bin/anydive-shim
# or only the helper:
cd shims/macos && swift build -c release   # .build/release/anydive-shim
```

The executor finds the helper in this order: `--target-opt shim=/path/to/anydive-shim`, the
`ANYDIVE_SHIM` environment variable, next to the executor binary, `shims/macos/.build/release`
or `.build/debug` in a source checkout, then `PATH`.

## Permissions

macOS asks for three permissions. Each one is granted to the app that starts the executor,
usually your terminal (Terminal, iTerm, or your editor's terminal), not to `anydive-shim` itself,
because macOS attributes a helper's requests to the app that launched it.

| Permission | System Settings, Privacy & Security | What needs it | Without it |
| --- | --- | --- | --- |
| Screen Recording | Screen & System Audio Recording | Frames and `still` readback | `permission_missing` from capture and `inspect still` |
| Accessibility | Accessibility | Posting input, `accessibility` and `text` readback | `permission_missing` from input and readback |
| Input Monitoring | Input Monitoring | Detecting human input (takeover) and the stop key | No takeover and no stop key. Do not run unattended without it |

To grant them:

1. Open System Settings, then Privacy & Security.
2. For each of the three sections above, click the add button (+) and choose your terminal app
   from Applications (for example `/System/Applications/Utilities/Terminal.app`), or turn on
   its switch if it is already listed.
3. Quit and reopen the terminal. Screen Recording in particular only applies after a restart.

You can also let macOS show its prompts: from the same terminal run

```bash
bin/anydive-shim --request-permissions
```

It prints the current state as JSON and opens the prompts for anything missing. It never changes
a setting by itself.

Check the state at any time:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"describe"}' | bin/anydive-shim
```

`permissions` in the reply lists `screen_recording`, `accessibility`, `input_monitoring` and
`post_events`. `anydive doctor` will report the same once it exists (A-10).

## Running unsigned in development

Signing and notarisation are release tasks (A-0.7). In development:

- `swift build` gives the helper an ad-hoc signature on Apple silicon, and locally built files are
  not quarantined, so Gatekeeper does not block it.
- Because the permissions belong to your terminal, rebuilding the helper does not reset them.
- If you start the executor some other way (a launch agent, an IDE run configuration), that
  process is the one that needs the permissions. If you granted a binary directly, macOS may drop
  the grant after a rebuild changes its signature; grant it again, or reset with
  `tccutil reset ScreenCapture`, `tccutil reset Accessibility` or `tccutil reset ListenEvent`
  and grant again.

## Safety behaviour

- **Stop key.** Press Escape twice within one second. The helper releases every key and button and
  the executor pauses. This works even when the model or network is stuck.
- **Takeover.** Moving the mouse or typing during a run pauses it: the helper aborts the running
  input and releases every key and button before it reports, so nothing stays held. The helper's
  own events carry a tag and never count as human input.
- **Capture exclusions.** Apps (by name or bundle id) and windows (by exact title) listed under
  `exclude_from_capture` in the policy are removed by ScreenCaptureKit before a frame exists, so
  they never leave the machine. The overlay is always excluded.
- **Secure fields.** Password fields are reported as `secure` and their value is never read.
- **Frames stay in memory.** Neither the helper nor the target writes images to disk.

## Overlay

A transparent window on each display that ignores clicks shows what the agent is doing:

- Before every command, a glowing ghost pointer glides to the target (150 to 250 ms), with a
  fading trail behind it. Clicks add a ripple (two for a double-click), drags a dashed path,
  scrolls a pair of chevrons in the scroll direction.
- A caption pill next to the pointer names the step: `Double-click`, `⌘-Click`, `Pressing ⌘S`,
  `Holding ⇧`, `Opening TextEdit`. Typed text is never shown, only `Typing (17 chars)`.
- The current step label from the brain sits at the top of the screen, and the brain's own
  strokes are drawn as before.

The session core sends these actions itself in interactive sessions (ADR-0013), so they appear
whatever brain drives the run. Colours are the brand deep blue and cyan glow. The overlay never
takes focus and is never in captured frames: ScreenCaptureKit excludes the helper's windows and
the windows are marked not shareable. When the policy asks for approval, a small card with Allow, Deny and a
countdown appears; no answer before the countdown ends is a deny. While the card is shown, moving
the mouse to click it does not pause the run.

## Manual checks

With the permissions granted, from the repo root:

```bash
make build
ANYDIVE_SHIM=$PWD/bin/anydive-shim go -C executor test -tags needs_permission -run Manual -v ./targets/macos
```

- `TestManualTextEdit` opens TextEdit, types a sentence, reads it back through accessibility and
  saves it to a temporary file.
- `TestManualOverlayNotCaptured` animates the overlay over the middle of the main display and
  checks that the captured pixels there do not change. Only region hashes are compared, in
  memory. It moves no pointer and types nothing.
- `TestManualTakeover` holds Shift and starts a slow pointer move; move the mouse yourself. The
  move must stop within 100 ms and no key may stay held.

All are skipped, with the missing permission named, when a permission is not granted.

## Limits in version 0.1

- Frames cross the pipe as base64 PNG. A shared-memory path is planned behind the same messages.
- A window whose title matches an exclusion can appear for up to 500 ms after it opens, until
  the capture filter refreshes. An excluded app launched during a run is filtered as soon as
  macOS reports the launch.
- `text` input is typed as Unicode characters, independent of the keyboard layout. `press` uses
  US-layout key codes for letters and symbols.
