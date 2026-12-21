# Setting up your Mac

This page lists every macOS setting AnyDive needs, and the fixes for the problems we actually hit
while testing on a real Mac. Do it once, before your first run on the `macos` target. The
browser target needs none of this.

You need macOS 14 or later. Voice and the ⌥Space prompt need macOS 26 or later.

## 1. Find out which app gets the permissions

macOS does not give permissions to AnyDive itself. It gives them to the app that started it, the
"responsible" app: Terminal, iTerm, VS Code, Claude Desktop, an agent host, and so on. Run this
from the same place you will run AnyDive from:

```sh
bin/anydive-shim --setup
```

The first lines name that app and its full path, for example:

```text
macOS grants them to the app that started this helper: Terminal
  (/System/Applications/Utilities/Terminal.app)
```

If you later run AnyDive from a different app, that app needs the permissions too.

## 2. Grant the permissions

`--setup` opens each System Settings pane in turn and waits for you to turn the switch on. It never
changes a setting itself. You can also do it by hand in **System Settings → Privacy & Security**:

| Pane | Needed for | Required |
| --- | --- | --- |
| Accessibility | Clicking and typing, reading the UI, noticing when you take over, the stop key | Yes |
| Screen & System Audio Recording | Seeing the screen | Yes |
| Microphone | Voice (`anydive voice`) | Only for voice |

Input Monitoring, Speech Recognition, Automation and Full Disk Access are **not** needed.

For voice, run `bin/anydive-shim --setup --voice` instead: it does the two above, then Microphone.

### The app is not in the list

Click **+** under the list and pick the app. If the app is hidden, for example a helper app inside
another app's support folder (some agent hosts run commands this way), press **⌘⇧G** in the file
picker and paste the full path that `--setup` printed.

## 3. Restart that app

macOS applies Screen Recording only after the app restarts. Quit it completely (⌘Q, not just
closing the window) and open it again.

Some agent hosts keep a background process alive even after you quit their main window. If the
permissions still look missing after a restart, open **Activity Monitor**, find the process named
in step 1, quit it, and then reopen the host.

## 4. Check

```sh
anydive --env-file ~/.anydive/env doctor --target macos
bin/anydive-shim --permissions          # JSON; add --voice to include the microphone
```

`doctor` names any missing permission and the command that fixes it.

## Voice listens only while you hold the key

That is push to talk: the mic is open only while right ⌥ is held, and macOS shows its orange mic
indicator for exactly that time. For always-on listening, double-tap right ⌥ (or start with
`anydive voice --hands-free`); double-tap again to stop. Pause for a moment after pressing before
you speak, so the first word is not cut off; Bluetooth headsets need a moment to switch to their
microphone.

## Microphone gives only silence

If voice reports `no_input`, macOS is handing AnyDive silent audio. Check:

- **System Settings → Sound → Input**: pick a working input device and watch its level meter
  move when you speak.
- **Laptop lid**: with the lid closed and an external display, the built-in mic is off. Use an
  external or headset mic.
- **Another app holding the mic**: a call or recording app can take it. Quit it and try again.
- **Microphone permission**: it belongs to the app from step 1, like the others.
- **Bluetooth headset**: when a headset's mic opens, the headset switches to call mode, which can
  take a moment or briefly drop audio. If it keeps failing, try another input in Sound → Input.

## Keys that AnyDive uses

| Key | What it does | If it clashes |
| --- | --- | --- |
| Escape twice within 1 s | Stops the run and releases every key and button | Always on |
| Move the mouse or type | Takes over: the run pauses | Always on |
| ⌥⏎ / ⌥⌫ | Allow / deny on an approval card, continue / stop on a "Your turn" card | Only active while a card shows |
| Hold right ⌥ | Push to talk (voice) | `anydive voice --hotkey right_command` (or `right_control`, `right_shift`) |
| Double-tap right ⌥ | Hands-free on or off: the mic stays open and each pause of about 0.8 s ends a sentence | Start with it on: `anydive voice --hands-free` |
| ⌥Space | Opens the prompt to type a task | `anydive voice --summon-key control+shift+k`, or `off` |

Launchers and input-method switchers often use ⌥Space or right ⌥ too. While voice is running,
AnyDive takes those keys, so the other app stops seeing them. If you need them elsewhere, change
AnyDive's keys as shown.

## During a run

- **Keep the screen unlocked and awake.** While the screen is locked AnyDive refuses all input,
  so a long run that lets the Mac go to sleep stops making progress. For long runs, keep it awake
  with `caffeinate -di anydive ...`.
- **Several displays work without any setup.** AnyDive follows the display that holds the window
  it is working in, including displays left of or above the main one and ones with different
  scales. You can take over from any display.
- **Hands off.** Any mouse or keyboard input from you counts as a takeover and pauses the run.
- **Other apps can pop up.** If a notification or another app's popup comes to the front during a
  run, AnyDive brings the app it is working in back by itself. You do not need to hide other
  apps.
- **Keyboard shortcuts assume a US layout.** Typed text works with any layout, but shortcuts such
  as ⌘S are sent as US key codes.
- **Hide apps you do not want seen.** List them under `exclude_from_capture` in your policy
  ([Policy and safety](policy.md)): they are removed from the screen image before it leaves the
  helper.

## Resetting

To start over with permissions, reset them and run `--setup` again:

```sh
tccutil reset Accessibility
tccutil reset ScreenCapture
tccutil reset Microphone
```

These commands reset the setting for every app, not just AnyDive's.

More detail on how the helper works: [macOS target and voice](targets/macos.md).
