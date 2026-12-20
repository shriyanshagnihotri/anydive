# Desktop note, macOS

Writes a short note in TextEdit and saves it, with the overlay showing each step. This example drives
your real mouse and keyboard, so it is documented rather than scripted: run it yourself, watch it, and
keep your hands ready to take over.

You need the [macOS quick start](../../README.md#quick-start-macos) done: permissions granted with
`bin/anydive-shim --setup`, and the executor started with `anydive executor start --target macos`.

```sh
anydive --env-file ~/.anydive/env run --target macos --max-cost 0.50 \
  --assert "file_exists:$HOME/Documents/anydive-note.txt" \
  "Open TextEdit, create a new plain text document, type: Remember to water the plants. Then save it as anydive-note.txt in Documents."
```

What to expect:

- A glowing pointer moves to each target before the click, with a caption such as `Opening TextEdit`
  or `Typing (29 chars)`. The text itself is never shown in captions or logs.
- A cyan outline marks the window being acted on.
- Saving a file is not a consequential action in the default policy, so no approval card appears. If a
  step needs one, a card at the top of the screen asks: `⌥⏎` allows, `⌥⌫` denies.
- Move the mouse or press a key and the run pauses (`Paused, you're driving`). Press Escape twice to stop.
- The `file_exists` check runs on the brain's machine after the run and decides success.

By voice instead (macOS 26 or later): run `anydive --env-file ~/.anydive/env voice`, hold right ⌥, say
the same instruction and release. Or press ⌥Space and type it.

Delete `~/Documents/anydive-note.txt` afterwards. More in [macOS target](../../docs/targets/macos.md).
