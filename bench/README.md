# AnyDive bench (A-9)

A fixed task suite, a runner and reports on speed, success and cost per model (C-11), so
decisions rest on numbers. Design and metric rules: [ADR-0008](../docs/adr/0008-bench-layout-metrics-and-drivers.md).

> **Held-out tasks.** `heldout/tasks.yaml` holds five tasks that only A-9 and A-0 may read.
> Every other agent: do not open, grep or quote it. See [heldout/README.md](heldout/README.md).

## Layout

| Path | Holds |
| --- | --- |
| `anydive_bench/` | Python package: task loader, trace reader, C-11 metrics, calibration scoring, prices |
| `anydive_bench/schema/task.schema.json` | JSON Schema for task files |
| `tasks/` | 29 visible tasks: 28 in the four group files (three on A-4's pages) and one long macOS task in `macos_long.yaml`, plus `calibration.yaml` |
| `heldout/` | Five held-out tasks (see above) |
| `suites/` | `full`, `browser`, `smoke` (CI regression), `calibration`, `heldout`, `r1-macos` (long macOS tasks for R-1) |
| `prices.yaml` | Price table with date and source, used for `cost_usd` |
| `fixtures/web/` | Synthetic web pages served on 127.0.0.1 by `fixture_server.py`; A-4 owns `form.html`, `table.html`, `delayed.html` |
| `fixtures/recorded/` | Recorded traces of the five smoke tasks plus `baseline.json` (regression mode) |
| `anydive_bench/drivers/` | `mock` (scripted plans), `replay` (recordings), `live` (A-5's loop) |
| `tests/` | Unit and end-to-end tests (the e2e tests build `mocks/executor` and skip without Go) |

## Task format

```yaml
tasks:
  - id: todo-add-item            # unique, kebab-case
    group: easy                  # easy | multi_step | recovery | ambiguous | calibration
    target: browser              # browser | macos
    instruction: Add "Buy oat milk" to the to-do list and save the list.
    start_url: "{base_url}/todo.html?run={run_id}"
    setup:                       # write_file | remove | http | command (argv) | close_documents (app); last two live macOS only
      - http: {method: DELETE, url: "{base_url}/api/state/{run_id}"}
    assertions:                  # C-10 kinds
      - {kind: http_json, url: "{base_url}/api/state/{run_id}/todo", pointer: /todos/0/text, equals: Buy oat milk}
      - {kind: text_visible, text: List saved}
    teardown: []
    time_limit_s: 90
    mock: {...}                  # how the mock driver plays it in CI (see the schema)
```

Placeholders: `{tmp}` is a fresh temporary directory per run, `{base_url}` the local fixture
server, `{run_id}` the run id. macOS tasks use only stock apps (TextEdit) and files under
`{tmp}`; nothing touches real accounts or the network beyond localhost.

| Group | Count | What it tests |
| --- | --- | --- |
| easy | 8 | One screen, one to three actions |
| multi_step | 10 | Several screens or sub-goals (one of them, in `macos_long.yaml`, is only in the `r1-macos` suite) |
| recovery | 6 | An error, popup, validation message or dialog to get past |
| ambiguous | 5 | The instruction states a goal, not the control to use |

## Metrics

C-11 metrics are pure functions in `anydive_bench/metrics.py`, computed from the C-7 trace of each
run. The exact rules (burst segmentation with the 500 ms gap, clocks, cost formula, R-1 and R-2
thresholds) are in ADR-0008.

## Running

All commands run from `bench/` with the brain's environment and need Go for the mock executor.
Each run writes `<out>/results.jsonl`, one C-7 trace per run under `<out>/runs/<run_id>/`, and
`<out>/report.md` plus `<out>/report.html` (per model and per group, median with p10-p90 and n for
every C-11 metric, R-1 and R-2 verdicts, cost from `prices.yaml` with its date). The console
prints one R-1/R-2 line per model.

```bash
cd bench
B="uv run --project ../brain --frozen python -m anydive_bench"

# Whole suite against the mocks (what CI runs; no keys, loopback only)
$B run --suite full --driver mock --models mock:steady,mock:flaky --repeat 1 --out out/mock

# CI regression mode (A-9.6): replay the five recorded smoke tasks, compare with baseline.json
$B regress --out out/regress
# after an intended change in timing or plans, re-record and refresh the baseline:
$B record --suite smoke --models mock:steady --out out/record && $B regress --update-baseline

# Rebuild a report, check every task file
$B report out/mock
$B validate
```

### R-1 and R-2 at G-1 (live, Claude)

One command gives the median `burst_gap_ms` (R-1), `task_success` and `repeat_success_10` (R-2)
over the full suite, 10 repeats per task. It needs A-5's loop (`anydive.loop.run_task`, see
ADR-0008), a running executor and the provider credentials the loop reads; the bench itself
holds no keys. macOS tasks need `--allow-commands` (they open TextEdit on files in `{tmp}`).

```bash
$B run --suite full --driver live --models anthropic:claude-sonnet-5-5 --repeat 10 \
   --executor-url ws://127.0.0.1:7878/v0/session --allow-commands --out out/g1-claude
```

With `--executor-url` runs go one at a time (one brain per session). R-1 stops when the median
burst gap is over 2.0 s; R-2 stops when success is under 70% or any task has
`repeat_success_10` under 8.

### G-2 two-provider comparison

Same suite, two models, browser tasks in parallel containers (one executor per run, `{port}` is a
free loopback port; the fixture server must be reachable from the container):

```bash
$B run --suite browser --driver live \
   --models anthropic:claude-sonnet-5-5,openrouter:qwen/qwen3.8-flash --repeat 10 --jobs 4 \
   --executor-cmd 'docker run --rm -p 127.0.0.1:{port}:7878 <browser executor image>' \
   --fixture-bind 0.0.0.0 --fixture-public-host host.docker.internal --out out/g2
```

`--fixture-bind 0.0.0.0` listens on every interface for the length of the run; the pages hold
only synthetic data, but use it on a trusted network. The bench's own checks always use
127.0.0.1. The report puts both models side by side in every table. Held-out tasks: `--suite heldout`
(A-0 and A-9 only).

## Development

```bash
cd bench
uv run --project ../brain --frozen pytest -q
uv run --project ../brain --frozen ruff check . && uv run --project ../brain --frozen ruff format --check .
uv run --project ../brain --frozen mypy
```
