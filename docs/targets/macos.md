# macOS target

Written by the macOS target work (A-3). For a first run, start with the
[macOS quick start](../../README.md#quick-start-macos) and [Setting up your Mac](../macos-setup.md). The macOS target lets the AnyDive executor see and operate a Mac. It has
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

AnyDive needs two permissions. macOS grants them to the app that started the executor (the
"responsible" app: your terminal, editor or agent host, for example Terminal or Orca Agents),
not to `anydive-shim` itself.

| Permission | System Settings, Privacy & Security | What needs it | Without it |
| --- | --- | --- | --- |
| Accessibility | Accessibility | Posting input, `accessibility` and `text` readback, watching for your input (takeover and stop key) | `permission_missing` from input and readback; no takeover |
| Screen Recording | Screen & System Audio Recording | Frames and `still` readback | `permission_missing` from capture and `inspect still` |

Input Monitoring is not needed. The helper watches human input with an active pass-through event
tap, which Accessibility authorises: it returns every event unchanged, never delays it beyond
copying a few fields, and re-enables itself if macOS disables it. `describe` still reports
`input_monitoring` for diagnostics.

### Guided setup

From the terminal or app you will run AnyDive from:

```bash
bin/anydive-shim --setup
```

It names the app macOS will attribute the permissions to, then for Accessibility and then Screen
Recording: shows the system prompt, opens the exact System Settings pane and waits until you turn
the switch on (it checks from a fresh process each second, up to 5 minutes). It says when that
app must be quit and reopened (Screen Recording applies only after a restart). It never changes a
setting itself.

```text
AnyDive needs two macOS permissions: Accessibility and Screen Recording.
macOS grants them to the app that started this helper: Terminal
Input Monitoring is not needed.

[1/2 Accessibility] already granted.
[2/2 Screen & System Audio Recording] needed to see the screen (frames and still readback).
  System Settings is open at Privacy & Security, Screen & System Audio Recording.
  Turn on Terminal there (use + to add it if it is not listed).
  Waiting for the grant... granted.

Quit and reopen Terminal before running AnyDive:
macOS applies Screen Recording to an app only after it restarts.
```

`bin/anydive-shim --permissions` prints the current state as JSON without prompting, and
`--request-permissions` only shows the prompts. Over the protocol:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"describe"}' | bin/anydive-shim
```

### Plan: a signed AnyDive Helper.app (release, A-0)

Today the permissions belong to whichever app launches AnyDive, so switching terminals means
granting again, and the prompts name that app rather than AnyDive. For releases:

1. Ship the helper as `AnyDive Helper.app` (bundle id `dev.anydive.helper`, `LSUIElement` true,
   so it has no Dock icon),
   with `anydive-shim` as its main executable and an icon from `assets/brand`.
2. Sign with a Developer ID certificate and the hardened runtime, notarise and staple. A stable
   signature keeps the grants across updates.
3. Have the executor start the helper through Launch Services (`open -a "AnyDive Helper" --args
   ...` or `NSWorkspace.openApplication`) with its stdin and stdout on a Unix socket instead of
   pipes, so macOS treats the helper as its own responsible app and the grants attach to AnyDive
   itself, whatever terminal runs the executor.
4. `--setup` then names "AnyDive Helper" and the doctor (A-10) checks the helper's grants.
5. Keep the pipe mode for development builds; the C-5 messages do not change.

## Running unsigned in development

Signing and notarisation are release tasks (A-0.7). In development:

- `swift build` gives the helper an ad-hoc signature on Apple silicon, and locally built files are
  not quarantined, so Gatekeeper does not block it.
- Because the permissions belong to your terminal, rebuilding the helper does not reset them.
- If you start the executor some other way (a launch agent, an IDE run configuration), that
  process is the one that needs the permissions. If you granted a binary directly, macOS may drop
  the grant after a rebuild changes its signature; grant it again, or reset with
  `tccutil reset ScreenCapture` or `tccutil reset Accessibility` and grant again.

## Safety behaviour

- **Stop key.** Press Escape twice within one second. The helper releases every key and button and
  the executor pauses. This works even when the model or network is stuck.
- **Takeover.** Moving the mouse or typing during a run pauses it: the helper aborts the running
  input and releases every key and button before it reports, so nothing stays held. The helper's
  own events carry a tag and never count as human input.
- **Capture exclusions.** Apps (by name or bundle id) and windows (by exact title) listed under
  `exclude_from_capture` in the policy are removed by ScreenCaptureKit before a frame exists, so
  they never leave the machine. The overlay is always excluded.
- **Locked screen.** While the login window is in front (screen locked, or another user's
  session), the helper refuses every input with `target_error` "the screen is locked", so text can
  never land in the password field.
- **Action window.** The executor remembers the app and window it acts in and reports it on each
  result (RFC 0002). If another app comes to the front on its own (a notification, a popup, an app
  activating itself) with no command and no human input to explain it, the executor brings the
  action window back within about a quarter of a second, through accessibility and without any
  input events (RFC 0011). A command planned on a frame that already showed the other app is
  refused as `stale_frame` so the planner looks again. If the app cannot be brought back, the
  next pointer or key command is refused and the new app adopted. After you take over, the app
  you chose is kept: AnyDive never pulls focus away from you. When a click of AnyDive's own
  brings another app forward, the keys and text planned with that click are refused once, so
  they are never typed into an app the planner did not mean.
- **Several displays.** Unless the brain names a display in `ready`, the executor captures the
  display that holds the action window and moves capture when the window moves to another
  display (RFC 0003). Frames say which display they show; frame ids keep counting, and a command
  planned on a frame of the previous display is refused as `stale_frame`. Displays left of or
  above the primary have negative global origins and may have a different scale; commands are
  always in frame pixels of the captured display, and the helper adds the display's origin.
  Taking over with the mouse or keyboard works on every display.
- **Secure fields.** Password fields are reported as `secure` and their value is never read.
- **Frames stay in memory.** Neither the helper nor the target writes images to disk.

## Overlay

A transparent window on each display that ignores clicks shows what the agent is doing. Actions
are drawn on the captured display, which is the one holding the action window:

- Before every command, a glowing ghost pointer glides to the target (150 to 250 ms), with a
  fading trail behind it. Clicks add a ripple (two for a double-click), drags a dashed path,
  scrolls a pair of chevrons in the scroll direction.
- A caption pill next to the pointer names the step: `Double-click`, `⌘-Click`, `Pressing ⌘S`,
  `Holding ⇧`, `Opening TextEdit`. Typed text is never shown, only `Typing (17 chars)`.
- A cyan outline glows around the action window (the front app's focused window), with its name
  above it, for example `TextEdit — note.txt`. It follows the window as it moves or changes, from
  the first command until the run ends.
- When you take the mouse or keyboard, the label pill at the top says `Paused, you're driving`,
  and `Resuming` when the brain resumes.
- The current step label from the brain sits at the top of the screen, and the brain's own
  strokes are drawn as before.

The session core sends these actions itself in interactive sessions (ADR-0013), so they appear
whatever brain drives the run. Colours are the brand deep blue and cyan glow. The overlay never
takes focus and is never in captured frames: ScreenCaptureKit excludes the helper's windows and
the windows are marked not shareable. When the policy asks for approval, a card at the top of the display
shows the action with `⌥⏎ Allow` and `⌥⌫ Deny` and a countdown; no answer before the countdown
ends is a deny. When the agent needs you to do something yourself (sign in, a password, 2FA, a
captcha) a "Your turn" card says what, and `⌥⏎ Continue` hands control back; `⌥⌫ Stop` ends
it (RFC 0005). The keys work only while a card is shown, and the buttons take clicks too.
Try the cards without a run: `bin/anydive-shim --card card.json` (it prints the answer), or
`--render card.png` to draw one offscreen. While the card is shown, moving
the mouse to click it does not pause the run.

### Pointing and labelling (harness only)

The overlay can also draw marks that do not act: a point, a ring, an arrow, a label and freehand
strokes at a region (ADR-0013). Nothing sends them during a run yet. Try them with a file such
as:

```json
{"marks": [
  {"kind": "ring", "region": {"x": 200, "y": 150, "width": 160, "height": 40}, "text": "Save"},
  {"kind": "arrow", "region": {"x": 200, "y": 150, "width": 160, "height": 40}}
]}
```

```bash
bin/anydive-shim --render-marks marks.json --out marks.png --size 1280x800  # offscreen
bin/anydive-shim --draw marks.json --seconds 6       # on the main display; add "display" for another
```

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
  move must stop within 100 ms and no key may stay held. It needs only Accessibility.

All are skipped, with the missing permission named, when a permission is not granted.

## Limits in version 0.1

- Frames cross the pipe as raw pixels, about 38 MB for a 4096x2304 display (ADR-0022). A helper built
  before 0.1.3 sends PNG, which still works but costs more time and CPU per frame.
- A window whose title matches an exclusion can appear for up to 500 ms after it opens, until
  the capture filter refreshes. An excluded app launched during a run is filtered as soon as
  macOS reports the launch.
- `text` input is typed as Unicode characters, independent of the keyboard layout. `press` uses
  US-layout key codes for letters and symbols.

## Voice (ADR-0014)

`anydive-shim --voice` is a separate helper process that the brain starts (`anydive.voice`). It
draws the mic pill near the bottom centre of the main display and turns speech into text on the
Mac with Apple's SpeechTranscriber. It needs macOS 26 or later. Audio never leaves the process
and is never written to disk.

| Do this | What happens |
| --- | --- |
| Hold right ⌥ and speak, then release | The pill listens and shows a level meter and your words as you speak. When you release, the text goes to the agent: a new task when idle, a revision during a run |
| Tap right ⌥ briefly | Cancels the utterance |
| Double-tap right ⌥ | Turns hands-free on or off. The mic stays open and each pause of 0.8 s ends an utterance |
| Press ⌥Space | Opens a prompt near the pointer, on that display. Type and press Enter: the text goes to the agent like a spoken instruction (a new task when idle, a revision during a run). Esc or ⌥Space again closes it |
| Click the pill | Starts listening. It ends after 0.8 s of silence or on a second click. During a run a click is human input, so the run pauses briefly first. Use the key mid-run |

The talk key is consumed by the voice helper, so it never counts as a takeover and does not work
as a modifier while voice is on. Pick another one with `--hotkey right_command`,
`right_control` or `right_shift`. Other options: `--hands-free` to start in hands-free mode, and
`--locale en-GB` to choose the speech model's language. The default is the system locale.
`--input-file x.wav` plays a file instead of the mic. It is for tests. `--summon-key` changes the
prompt's key, for example `control+shift+k` (modifiers: control, option, command, shift; at
least one of the first three), or turns it off with `off`. The prompt key is consumed like the
talk key, and the prompt never brings the helper to the front, so the action window stays as it
was. Typing in it mid-run is human input and pauses the run, like any key press.

Permission: Microphone, granted to the same app as the others.

```bash
bin/anydive-shim --setup --voice          # the two required permissions, then Microphone
bin/anydive-shim --permissions --voice    # {"microphone":"granted"}
```

Speech Recognition is not needed. The talk key's event tap is authorised by Accessibility. If
the mic delivers only silence (another app holds it, the lid is closed, or access is off), the
helper reports `no_input` and the brain prints it.
