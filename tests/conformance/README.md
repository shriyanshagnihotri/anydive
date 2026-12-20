# Conformance kit (A-1.5)

Checks an executor against C-1 to C-3 (`proto/`, ADR-0002). Design: ADR-0005.

## Run it

```bash
make conformance                         # self-check: kit vs mock executor, plus every --break
tests/conformance/run.sh --executor-cmd 'bin/anydive-executor --target fake --fake-script {script} --addr {addr}'
tests/conformance/run.sh --executor-url ws://127.0.0.1:7878/v0/session   # portable scenarios only
tests/conformance/run.sh --executor-cmd '...' -j 4 --record-dir /tmp/traffic scenarios/rule3-batch-halts.yaml
```

`{addr}` is a free `127.0.0.1:port`, `{script}` a `FakeScreen` JSON file
(`proto/schemas/testing/fake_screen.schema.json`) written per scenario; `{host}` and `{port}` also
work. The executor must serve `ws://{addr}/v0/session`.

### On a real desktop

Scenario coordinates are written for a bare frame, so on a real Mac a click at `(10, 10)` lands
on the Apple menu. Desktop mode keeps the kit inside one window:

```bash
# first open a scratch document in TextEdit on the captured display
tests/conformance/run.sh --executor-url ws://127.0.0.1:7878/v0/session --target-app TextEdit
```

The kit launches the target app in a session of its own and reads its window bounds from the
result (RFC 0002). It then moves every point and inspect region that lies on the frame into that
window; points off the frame stay off it, for `out_of_bounds`. `no_message` checks for frames
ignore a frame whose `changed_region` lies wholly outside the window, such as the menu-bar clock.
A scenario that cannot be made safe says why in `desktop:` and is skipped (`code-not-allowed`
launches a URL, which opens the default browser). Required coverage is checked only when the
default scenario set runs, so a run with named scenarios exits 0 when they pass.

The mock brain replays scenarios against a running executor:

```bash
PYTHONPATH=mocks/brain uv run --project brain python -m mockbrain --url ws://127.0.0.1:7878/v0/session \
  --record /tmp/run.jsonl tests/conformance/scenarios/c1-hello-and-envelope.yaml
(cd mocks/executor && go run . --addr 127.0.0.1:7878 [--script screen.json] [--break rule])
```

## Scenario format

```yaml
name: rule3-batch-halts          # = file name
description: one line
covers: [rule-3, code:batch_halted]   # rule-1..rule-5, code:<C-3 code>, c1-<topic>
breaks: [no_batch_halt]          # mock --break rules this scenario must catch
screen: {...}                    # FakeScreen script; makes the scenario non-portable
ready: {...}                     # merged over the default ready body (max_fps 10, max_width 1280, png)
handshake: full                  # full (hello, ready, instruction 1, first frame) or hello
auto_instruction: true
steps:
  - command: {id: c1, type: click, args: {x: 10, y: 10}}   # defaults: batch b1, current revision,
                                                           # state ready, based_on_frame $frame
  - results: [{id: c1, status: succeeded, held_modifiers: []}]   # next results, in order
```

Steps: `command` (`register: false` for commands that must get no result), `instruction`,
`resume`, `ready`, `approval_request`, `overlay`, `stop`, `send` (any type and body), `raw`,
`sleep` (ms), `results`, `no_result` (ms), `no_message` ({type, ms}), `expect` ({type, body
subset, changed_region_intersects}), `expect_error` (code), `expect_closed`, `wait_frame`,
`reconnect`, `second_connection`. Any step takes `timeout` (ms, default 3000). `$frame` is the
latest frame id, `$frame0` the first of the connection. YAML `on:` is a plain key here.

Besides the steps, every message is checked continuously: schema, hello first, session and seq,
frame rate and change-only frames, one result per command in first-seen order, readback before
result.
