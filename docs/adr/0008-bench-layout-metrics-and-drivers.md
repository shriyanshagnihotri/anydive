# ADR-0008: Bench packaging, C-11 metric rules and the agent driver seam

- Status: accepted
- Date: 2026-12-20
- Agent: A-9
- Related: C-7, C-10, C-11, R-1, R-2, D-10, ADR-0002, ADR-0004, ADR-0005

## Context
The bench (A-9) must run end to end in CI before the loop (A-5), the trace store (A-8) or the
real targets (A-3, A-4) exist, and later produce the G-1 and G-2 numbers from the same code.
C-11 names the metrics in one line each; several need a precise rule before two people can get
the same number from the same trace.

## Decision

**Packaging.** `bench/anydive_bench/` is a Python package that runs in the brain's uv
environment: `cd bench && uv run --project ../brain --frozen python -m anydive_bench ...`.
`bench/pyproject.toml` holds only tool settings (ruff, mypy strict, pytest), no `[project]`, so
there is one lockfile and no second dependency set. The bench uses only what the brain's
environment already has (pydantic, pyyaml, jsonschema, websockets); reports are rendered with the
standard library. Tests live in `bench/tests/`.

**Task format.** YAML files validated by `bench/anydive_bench/schema/task.schema.json`: id,
group (`easy`, `multi_step`, `recovery`, `ambiguous`, `calibration`), target, instruction,
`start_url` (browser), setup and teardown steps (`write_file`, `remove`, `http`, `command`,
`close_documents`),
C-10 assertions, `time_limit_s`, and a `mock` block used only by the mock driver. Placeholders
`{tmp}`, `{base_url}`, `{run_id}`. Suites in `bench/suites/` select tasks. Five held-out tasks
live in `bench/heldout/tasks.yaml`; other agents must not read it.

**Who judges a task (D-10).** The bench, not the agent. After a run the bench checks
`file_exists` and `http_json` assertions itself (files on disk, the fixture server's state
endpoint). `text_visible`, `element_state` and `url_is` need the screen, so they are taken from
the trace's `checks` rows, matched by canonical assertion JSON; a missing or `unknown` verdict
counts as a fail. `task_success` is true only when every assertion passed.

**Metric rules (C-11), all pure functions in `anydive_bench/metrics.py`.**
- Clocks: `results` and `frames` are executor-clock micros, `model_calls` and `commands`
  brain-clock micros (C-7). Each metric uses one clock only.
- Executed commands: those whose result has `started_us` and `finished_us`, excluding the `stop`
  declaration, sorted by `started_us`.
- Burst: a new burst starts when `started_us` of a command is more than 500 ms after
  `finished_us` of the previous one. `burst_gap_ms` is the difference between the `started_us`
  of the first commands of consecutive bursts; `actions_per_burst` is the burst size.
- `first_action_ms` = `first_action_us - started_us` per model call.
- `exec_ms` = `finished_us - started_us`, grouped by command type. `queue_wait_ms` from
  `queue_wait_us`.
- `settle_ms` = from the last `finished_us` of a burst to the first frame `captured_at_us` at or
  after it; bursts without a later frame contribute nothing.
- `stale_rejections`, `superseded_rejections` = results with those error codes.
- Tokens: `input_tokens` includes cached tokens. Cost per call =
  `(input - cached) * input_price + cached * cached_price + output * output_price`, prices per
  million tokens from `bench/prices.yaml` (with `as_of` and source, printed on every report).
  A model missing from the table falls back to the trace's `cost_usd`; with neither, the run's
  cost is reported as unknown, never as zero.
- `repeat_success_10` = `10 * passes / runs`, reported with the raw `passes/runs`.
- Aggregates: median with p10 and p90 (inclusive quantiles), min, max and n.
- R-1 passes when the median `burst_gap_ms` over all runs of the suite is at most 2,000 ms. R-2
  passes when task success over all runs is at least 70 % and no task has
  `repeat_success_10` below 8.

**Agent driver seam.** The runner talks to an `AgentDriver` with one method,
`async run(request: RunRequest) -> RunOutput`. `RunRequest` carries the task (placeholders
expanded), the model reference, the run id, the trace path to write C-7 JSON lines to, the
executor URL and the time limit. `RunOutput` carries the outcome and an optional error. Drivers:
- `mock`: plays the task's `mock.plan` against a fresh mock executor (ADR-0005) per run as a
  brain would: hello, ready, commands with `based_on_frame`, inspect, simulated model calls with
  token counts. Mock "models" (`mock:steady`, `mock:flaky`) vary think time and inject faults
  from a seeded RNG. It measures the harness, not a model.
- `replay`: replays a recorded trace's model calls and command batches with their recorded
  timing against the mock executor. It is the CI regression mode (A-9.6): the five smoke tasks
  are recorded in `bench/fixtures/recorded/` with `{tmp}`, `{base_url}` and `{run_id}` put back,
  and a replay regresses when success, command count or burst count changes, or the median
  burst gap moves by more than 25% or 150 ms (whichever is larger) from `baseline.json`.
- `live`: calls A-5's loop entry point. It expects
  `anydive.loop.run_task(instruction, *, executor_url, model, trace_path, run_id,
  start_url=None, assertions=(), time_limit_s, max_steps=None) -> outcome` (async) and writes
  the C-7 trace at `trace_path` through the default `JsonLinesTraceSink`. If the real signature
  differs, only `drivers/live.py` changes.
Until A-8's SQLite store lands the bench reads JSON lines; `anydive_bench/trace.py` is the only
place that knows the storage.

## Consequences
A-5 can see exactly what the bench needs from the loop, and A-8 needs only a second reader. The
mock numbers in CI prove the pipeline, not AnyDive's speed. The R-1 and R-2 numbers at G-1 come
from the live driver with the same metric code.
