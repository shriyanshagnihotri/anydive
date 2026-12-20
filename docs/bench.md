# Bench

The bench runs a fixed suite of tasks against one or more models and reports speed, success and cost
per model, using the C-11 metric names. Tasks run on synthetic pages in
[`bench/fixtures/web/`](../bench/fixtures/web/README.md), served on 127.0.0.1, and on stock macOS apps
with files in a temporary directory; never on real accounts or sites. Success is judged by the
bench's own checks of each task's assertions, not by the agent's claim (D-10). The full reference,
including the task format and the metric rules, is [`bench/README.md`](../bench/README.md) and
[ADR-0008](adr/0008-bench-layout-metrics-and-drivers.md).

## Running it

The bench needs the checkout's bench package and the brain's development environment, so run it with
`uv` from the repo, not from the tool install:

```sh
cd brain
uv run --frozen anydive bench run --suite full --driver mock --models mock:steady --repeat 1 --out ../out/mock
```

That plays scripted plans against the mock executor: no keys, no browser, loopback only. It is what
CI runs. Live runs need a running executor and the provider keys:

```sh
( set -a; . ~/.anydive/env; set +a; cd brain && \
  ANYDIVE_POLICY=../policy/bench.yaml uv run --frozen anydive bench run --suite browser --driver live \
    --models anthropic:claude-sonnet-5-5 --repeat 1 \
    --executor-url ws://127.0.0.1:7879/v0/session --out ../out/browser )
```

Use [`policy/bench.yaml`](../policy/bench.yaml): it preapproves the consequential actions the tasks
need, on loopback hosts only, so unattended runs are not denied. `--models` takes a comma-separated
list of `provider:model` references; `--repeat 10` gives the R-2 repeat metric; `--jobs` runs several
at once with `--executor-cmd` starting one executor per run. See `anydive bench run --help` in the
[CLI reference](cli.md#anydive-bench-run).

| Suite | Tasks |
| --- | --- |
| `smoke` | Five tasks, replayed from recordings in CI |
| `browser` | The 22 browser tasks |
| `full` | The 28 visible tasks in the four group files, browser and macOS |
| `r1-macos` | The long macOS task in `tasks/macos_long.yaml` (six or more bursts per run), for R-1 on a Mac; needs `--allow-commands` and a live executor |
| `heldout` | Five held-out tasks; only A-9 and A-0 run it ([`bench/heldout/README.md`](../bench/heldout/README.md)) |
| `calibration` | Click accuracy per model on `calibration.html`; not part of R-1 or R-2 |

## Reading a report

Each run writes `results.jsonl`, one C-7 trace per run under `runs/`, and `report.md` plus
`report.html`: per model and per task group, the median with p10 to p90 and n for every metric, the R-1
and R-2 verdicts, and cost from `bench/prices.yaml` with its date.

| Metric | Meaning |
| --- | --- |
| `task_success` | Share of runs whose assertions all passed |
| `repeat_success_10` | Passes out of 10 repeats of the same task |
| `burst_gap_ms` | Time between one burst of actions and the next. R-1 stops the project above 2.0 s median |
| `first_action_ms` | Time from the instruction to the first action |
| `cost_usd` | Model cost per run |

R-2 stops the project when success is under 70 % or any task passes fewer than 8 of 10 repeats.

## Results so far

Only numbers the bench has produced, on the browser suite:

| Configuration | Runs | Success | Median burst gap | Source |
| --- | --- | --- | --- | --- |
| Claude Sonnet 5.5 alone | 44 | 89 % | 3121 ms | [ADR-0015](adr/0015-non-claude-planners-judge-router.md) |
| Qwen4 35B-A3B alone | 66 | 79 % | 1417 ms | ADR-0015 |
| DeepSeek V4.1 Flash alone | 66 | 58 % | 1174 ms | ADR-0015 |
| Fast planner (Qwen4) with Claude fallback, repair at done | 220 | 100 % | 1717 ms | [G-1](gates/g1.md) |
| Same, G-2 follow-up (after `hand_off`, #88) | 213 | 95 % | 2231 ms | [G-2](gates/g2.md#history-follow-up-run-384b9bc) |
| Same, G-2 final (after #106) | 220 | 99.5 % | 1364 ms | [G-2](gates/g2.md#final-run-0d65975) |
| Claude Sonnet 5.5 alone | 44 | 84 % | 2524 ms | [G-2](gates/g2.md) |
| Qwen4 35B-A3B alone | 220 | 95 % | 1395 ms | [G-2](gates/g2.md) |

On macOS, the G-1 evidence run passed `textedit-hello-save` 10/10 with Claude and 10/10 with the fast
planner ([G-1](gates/g1.md#macos-evidence-run-a-3-2026-12-20)). That task is done in one burst, so it
cannot measure R-1; the long `r1-macos` suite waits for a live run. These are this project's own measurements on synthetic
pages; AnyDive makes no speed or success claims against other products.

## Adding a task

Add an entry to a file in `bench/tasks/` (the format is in [`bench/README.md`](../bench/README.md#task-format)),
add its id to a suite, and check every task file with `uv run --frozen anydive bench validate` from
`brain/`. A task needs assertions the bench can check from readback or the fixture server's state,
and a `mock` plan so CI can play it.
