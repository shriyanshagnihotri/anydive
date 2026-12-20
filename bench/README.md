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
| `tasks/` | 25 visible tasks in four groups, plus `calibration.yaml` |
| `heldout/` | Five held-out tasks (see above) |
| `suites/` | `full`, `browser`, `smoke` (CI regression), `calibration`, `heldout` |
| `prices.yaml` | Price table with date and source, used for `cost_usd` |
| `fixtures/web/` | Synthetic web pages; A-4 owns `form.html`, `table.html`, `delayed.html` |
| `tests/` | Unit tests |

## Task format

```yaml
tasks:
  - id: todo-add-item            # unique, kebab-case
    group: easy                  # easy | multi_step | recovery | ambiguous | calibration
    target: browser              # browser | macos
    instruction: Add "Buy oat milk" to the to-do list and save the list.
    start_url: "{base_url}/todo.html?run={run_id}"
    setup:                       # write_file | remove | http | command (argv, live macOS only)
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
| easy | 7 | One screen, one to three actions |
| multi_step | 7 | Several screens or sub-goals |
| recovery | 6 | An error, popup, validation message or dialog to get past |
| ambiguous | 5 | The instruction states a goal, not the control to use |

## Metrics

C-11 metrics are pure functions in `anydive_bench/metrics.py`, computed from the C-7 trace of each
run. The exact rules (burst segmentation with the 500 ms gap, clocks, cost formula, R-1 and R-2
thresholds) are in ADR-0008.

## Development

```bash
cd bench
uv run --project ../brain --frozen pytest -q
uv run --project ../brain --frozen ruff check . && uv run --project ../brain --frozen ruff format --check .
uv run --project ../brain --frozen mypy
```
