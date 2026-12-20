# Browser target (A-4)

C-4 target that drives Chromium over the DevTools protocol. Design and defined behaviour:
[ADR-0009](../../../docs/adr/0009-browser-target-behaviour.md).

## Run

Through the executor (registered as `browser`; options are `--target-opt key=value`, ADR-0007):

```bash
make build
# headless, the default
bin/anydive-executor --target browser --target-opt url=http://127.0.0.1:8000/form.html
# headed on a laptop, with human-input takeover
bin/anydive-executor --target browser --target-opt headless=false
# in the container (docker/executor-browser)
docker run --rm -p 127.0.0.1:7878:7878 anydive-executor-browser
```

Serve the fixtures with `python3 -m http.server -d bench/fixtures/web 8000 --bind 127.0.0.1`.

| Option | Default | Meaning |
| --- | --- | --- |
| `headless` | `true` | `false` opens a window |
| `chrome` | found on PATH / usual locations | Chromium or Chrome binary |
| `attach` | | DevTools URL of a running browser; the target opens its own tab in a new browser context |
| `url` | `about:blank` | first page |
| `width`, `height` | `1280`, `800` | fixed viewport in CSS pixels (scale 1) |
| `no-sandbox` | `false` | needed in most containers |
| `user-data-dir` | fresh temp profile | profile directory |
| `download-dir` | | allow downloads here; otherwise denied |
| `human-input` | on when headed | report human mouse/keyboard input as takeover |
| `allow-file` | `false` | let `launch` open `file://` URLs |
| `capture-format` | `png` | `jpeg` is faster, lossy |

## Test

```bash
cd executor
go test -race ./targets/browser/                          # unit tests; integration tests skip
ANYDIVE_BROWSER_TESTS=1 go test -race ./targets/browser/  # drive headless Chrome over the fixtures
```

`ANYDIVE_BROWSER_TESTS_CHROME` picks the browser binary. The integration tests serve
`bench/fixtures/web` on loopback and touch no other network. `TestFormFill` is the A-4 acceptance
run: it fills and submits `form.html` with input commands and reads the confirmation back
through `dom`.

Over the wire, with the executor and the mock brain (needs `cd brain && uv sync`):

```bash
make build
tests/conformance/run.sh --executor-url ws://127.0.0.1:7878/v0/session   # with bin/anydive-executor --target browser running
executor/targets/browser/testdata/e2e/run.sh bin/anydive-executor          # form fill + dom readback
```
