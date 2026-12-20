# Browser target

The browser target lets the executor drive Chromium (or Google Chrome) through the Chrome DevTools
Protocol. It needs no screen or accessibility permission, runs headless by default, and is what the
[browser quick start](../../README.md#quick-start-browser) and the bench use. Its defined behaviour is
in [ADR-0011](../adr/0011-browser-target-behaviour.md); the code is in
[`executor/targets/browser/`](../../executor/targets/browser/README.md).

## Start it

The simplest way is through the CLI, which runs `bin/anydive-executor` in the background on loopback
port 7879 and remembers it for later `anydive run --target browser`:

```sh
anydive executor start --target browser            # headless
anydive executor start --target browser --headed   # with a window you can watch and take over
anydive executor status --target browser
anydive executor stop --target browser
```

The log is in `$ANYDIVE_HOME/executor/browser.log`. Pass target options with
`--target-opt KEY=VALUE`, or start the executor yourself:

```sh
bin/anydive-executor --target browser --addr 127.0.0.1:7879 --target-opt headless=false
```

| Option | Default | Meaning |
| --- | --- | --- |
| `headless` | `true` | `false` opens a window |
| `chrome` | usual install locations, then `PATH` | Chromium or Chrome binary |
| `attach` | | DevTools URL of a running browser; the target opens its own tab in a new browser context |
| `url` | `about:blank` | First page |
| `width`, `height` | `1280`, `800` | Fixed viewport in CSS pixels, at scale 1 |
| `no-sandbox` | `false` | Needed in most containers |
| `user-data-dir` | fresh temporary profile | Profile directory. The temporary one is removed at the end |
| `download-dir` | | Allow downloads into this directory. Without it every download is denied |
| `human-input` | on when headed | Treat your mouse and keyboard in the window as a takeover |
| `allow-file` | `false` | Let `launch` open `file://` URLs |
| `capture-format` | `png` | `jpeg` is faster and lossy |

`anydive doctor --target browser` checks that a Chrome binary can be found.

## What it does

- **Frames.** Screenshots of the page at the fixed viewport, so frame pixels, CSS pixels and the
  coordinates the model uses are the same.
- **Input.** Every C-2 command (`click`, `move`, `drag`, `scroll`, `text`, `press`, `hold`, `release`,
  `launch`, `wait`, `inspect`) through DevTools input events.
  A `drag` presses, sends every planned move along its `path` with the button held (at least 8,
  so canvas apps such as Excalidraw draw it), settles onto `to` with three short moves, waits two
  rendered frames, releases and waits two more frames, so the next stroke starts fresh (RFC 0009).
  In a headed browser, keep the real pointer off the window while a run draws: a physical mouse
  move over the page is not taken as a takeover (only clicks, wheel and keys are), and while our
  button is held the page sees it as part of the stroke.
- **Readback** for checks and grounding: `dom` (a compact element tree with bounds, and for form
  controls the form's `action` and `method`, and a submit button's own `formaction`), `text`,
  `accessibility` and `still`. Every readback carries the page URL, so a `url_is` check can be
  decided. Password fields are reported as `secure` and their value is never read. Readback scripts
  run in an isolated world, so the page cannot see or change them.
- **Fresh start.** Each `launch` waits until a frame of the new page has been sent, so a run never
  plans on the previous run's last page.
- **Dialogs, downloads and new tabs** follow ADR-0011: downloads are denied unless `download-dir` is
  set.
- **Device pixel ratio.** The page keeps the window's own device pixel ratio: 1 headless, 2 for a
  headed window on a Retina screen. The display is described in native pixels with that scale
  (2560x1600 at scale 2 for the default 1280x800 viewport), so frames and input agree; the core maps
  frame pixels to CSS points. Forcing ratio 1 on a Retina window made Chromium switch ratios for
  every screenshot, and canvas apps such as Excalidraw then drew at twice the coordinates.
  Screenshots and pointer events never overlap either, in case the ratios still differ (a window
  moved to another screen).
- **Headed window in the background.** Chromium starts with background throttling off
  (`--disable-backgrounding-occluded-windows`, `--disable-renderer-backgrounding`,
  `--disable-background-timer-throttling`, `--disable-features=CalculateNativeWinOcclusion`) and its
  window is brought to the front once at start. A window behind other windows keeps painting and
  is left where it is. A minimized window or a hidden Chromium app stops rendering whatever the
  flags, so before each command the target brings its own window back to the front (this activates
  it) and says so in the result detail. Attached browsers are never moved.
- **Stop key and takeover** (headed only): Escape twice within a second stops the run; using the mouse
  or keyboard in the window pauses it.

The browser target has no overlay, so approvals are asked in the terminal by `anydive run` (see
[Policy and safety](../policy.md#approvals)).

## Allowed sites

The policy's `allow.domains` list is checked when a `launch` opens a URL. Navigation by clicking a link
is not checked by the executor yet (an open follow-up for the browser and core work); the safety gate
classifies such a click as `leave_allowlist` when it can read the link's target. Keep runs on pages you
own, such as `bench/fixtures/web/`.

## In a container

[`docker/executor-browser/`](../../docker/executor-browser/README.md) builds an image with the executor
and a headless Chromium:

```sh
docker build -f docker/executor-browser/Dockerfile -t anydive-executor-browser .
docker run --rm --network host anydive-executor-browser \
  --target browser --target-opt no-sandbox=true --addr 127.0.0.1:7878
```

The image listens on 127.0.0.1:7878, the executor's own default. That is not the 7879 that
`anydive executor start --target browser` uses, so point the brain at it explicitly:
`anydive run --target browser --executor-url ws://127.0.0.1:7878/v0/session ...` (or set
`ANYDIVE_EXECUTOR_URL`). Without either, `anydive run` uses an executor the CLI started for the
target if there is one, and otherwise the default URL, which is this same 7878.

With `--network host` the brain connects over loopback. A brain on another machine needs the executor's
TLS options (`--tls-cert`, `--tls-key`) and `ANYDIVE_EXECUTOR_TOKEN` on both sides; the brain refuses a
non-loopback executor without `wss://` and a token (see [Configuration](../configuration.md)).

## Tests

```sh
cd executor
go test -race ./targets/browser/                          # unit tests
ANYDIVE_BROWSER_TESTS=1 go test -race ./targets/browser/  # drives headless Chrome over the fixtures
ANYDIVE_BROWSER_TESTS=1 ANYDIVE_HEADED_TESTS=1 go test ./targets/browser/ -run Headed  # macOS: opens windows
```

The browser target passes the portable scenarios of the [conformance kit](../../tests/conformance/README.md).
