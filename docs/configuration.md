# Configuration

AnyDive reads its settings from environment variables and from one optional TOML file. This page
documents contract C-9 as implemented in
[`brain/anydive/config.py`](../brain/anydive/config.py).

`make docs-check` fails when this page and the loader disagree: every variable and key below is read
by `config.py`, and everything `config.py` reads is listed here.

## Where settings come from

1. **Environment variables.** API keys come only from here (D-12).
2. **`$ANYDIVE_HOME/anydive.toml`**, for settings that are not secret. The file is optional.

Where both set the same thing, the environment variable wins.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | unset | Claude through Anthropic's API. With only this key set, every model role uses Claude |
| `OPENROUTER_API_KEY` | unset | Other models through OpenRouter. Optional |
| `OPENAI_API_KEY` | unset | OpenAI models through OpenAI's API. Optional, off by default (D-5) |
| `ANYDIVE_HOME` | `~/.anydive` | Holds `anydive.toml` and the `runs/` directory |
| `ANYDIVE_EXECUTOR_URL` | `ws://127.0.0.1:7878/v0/session` | Where the brain finds the executor. Overrides `[executor] url` |
| `ANYDIVE_EXECUTOR_TOKEN` | unset | Bearer token. Required when the executor is not on loopback |
| `ANYDIVE_POLICY` | unset | Path to a policy file. Overrides `[policy] path` |
| `ANYDIVE_RECORD` | off | `1`, `true`, `yes` or `on` (any case) stores frames for the run |

Keys are wrapped so that they never appear when the configuration is printed or logged.
`anydive --env-file FILE` reads `NAME=value` lines from a file into the process before anything else
runs, without overriding variables already set, and never prints the values.

## The config file

`$ANYDIVE_HOME/anydive.toml`. Every key is optional. This example shows the defaults, except for the
OpenRouter models and `fast_planner`, which are unset by default:

```toml
[models]
planner = "anthropic:claude-sonnet-5-5"
gate    = "anthropic:claude-haiku-5-5"
easy    = "openrouter:qwen/qwen3.8-flash"
judge   = "openrouter:qwen/qwen4-35b-a3b"

[capture]
max_fps = 4
max_width = 1280

[loop]
freshness_ms = 1500
keep_frames = 3
route_easy = false
fast_planner = "openrouter:qwen/qwen4-35b-a3b"   # unset by default
fast_planner_targets = ["browser"]
think_targets = ["browser"]
max_repairs = 2
derive_checks = true
compose_drawings = true

[executor]
url = "ws://127.0.0.1:7878/v0/session"

[policy]
path = "~/.anydive/policy.yaml"
```

| Key | Default | Meaning |
| --- | --- | --- |
| `models.planner` | `anthropic:claude-sonnet-5-5` | Model that plans the next batch of commands |
| `models.gate` | `anthropic:claude-haiku-5-5` | Model for the safety gate's risk check |
| `models.easy` | `anthropic:claude-haiku-5-5` | Cheaper model for easy steps |
| `models.judge` | `anthropic:claude-sonnet-5-5` | Second model that judges whether a step passed |
| `capture.max_fps` | `4` | Most frames per second the executor may send |
| `capture.max_width` | `1280` | Frames wider than this are scaled down |
| `loop.freshness_ms` | `1500` | Freshness window in milliseconds. A coordinate command is rejected as `stale_frame` (C-3) when capture stalled for longer than this, or when its target changed since its frame for reasons other than its own batch (RFC 0010) |
| `loop.keep_frames` | `3` | Number of recent frames the loop keeps. Its exact use is defined by the brain loop (pending A-5) |
| `loop.route_easy` | `false` | Send easy steps to `models.easy` (ADR-0016). An easy step is one right after a planner turn whose actions all succeeded. When `easy` is on another provider than the planner, each easy step gets a fresh conversation and may make at most one named click followed by typing or a key |
| `loop.executor_model` | unset | Fast executor model (ADR-0017), e.g. `openrouter:qwen/qwen4-35b-a3b`. When set and the planner is Claude, Claude may name up to 6 steps in one `plan_steps` call; each is grounded from a DOM readback by its label (the model points at it only when no node carries the label), acted on and checked by readback before the next. Any doubt stops the chain and returns to Claude. Unset, or without that provider's key: off. Turns `route_easy` off |
| `loop.fast_planner` | unset | Fast planner (ADR-0018), e.g. `openrouter:qwen/qwen4-35b-a3b`. When set and the planner is Claude, the fast model plans first with named steps (`plan_steps`), each grounded and checked by readback; Claude takes over on a chain break, a refused or invalid plan, no screen change, or turns without progress. The fast model cannot finish: its `done` is checked against the task's assertions, or confirmed by Claude when there are none. Also serves as the executor model when `loop.executor_model` is unset. Unset, or without that provider's key: off |
| `loop.fast_planner_targets` | `["browser"]` | Targets on which `loop.fast_planner` is used. On any other target the run behaves as if `fast_planner` were unset. macOS is left out by default: there Claude finishes short tasks such as `textedit-hello-save` in one burst, and the fast planner only added turns (median 11.1 s against 9.7 s, $0.031 against $0.023 a run). Add `"macos"` to try it there |
| `loop.think_targets` | `["browser"]` | Targets on which the Claude planner thinks (adaptive thinking) before it acts. On any other target it plans with thinking off, so each turn's first action starts sooner. macOS is left out by default: on r1-macos ×10 thinking off cut the median burst gap from 4815 ms to 2787 ms and the first action from 3.6 s to 2.1 s, at $0.050 against $0.057 a run. Add `"macos"` to think there. Other planners ignore it |
| `loop.max_repairs` | `2` | Verify-and-repair at done (ADR-0019). When the planner declares the task done, the checks run first; if one fails or stays unknown, Claude gets the failing checks with the newest frame and readback and makes repair turns, up to this many times. Out of repairs: the run fails with "verification failed after N repairs". `0` turns it off: the end check decides, as before |
| `loop.derive_checks` | `true` | With no assertions given, Claude derives 1-3 success criteria (`text_visible`, `element_state`, `url_is`, `file_exists`) from the instruction at run start, alongside the first planner turn (ADR-0019). A derived criterion that does not pass goes to the judge, then to one Claude confirm against the instruction, before a repair |
| `loop.compose_drawings` | `true` | Drawing phase (ADR-0021). When the instruction asks for a drawing and the planner is Claude, AnyDive first explores the app (which tools and colour controls exist, proved by one test stroke each, then undone), then composes the whole picture in one high-effort Claude call as layers from back to front, and draws it layer by layer, checking each layer against a screenshot and redrawing what is missing. The planner then gets a note of what was drawn. `false` turns it off: the planner draws step by step |
| `executor.url` | `ws://127.0.0.1:7878/v0/session` | Same as `ANYDIVE_EXECUTOR_URL` |
| `policy.path` | unset | Same as `ANYDIVE_POLICY`. `~` is expanded |

Other sections and keys are ignored.

## Model references

A model reference is `provider:model`. The provider is one of `anthropic`, `openrouter` or `openai`.
Everything after the first `:` is the model name, which may contain `/` or `:`.

The four roles are `planner`, `gate`, `easy` and `judge`. Any other role in `[models]` is an error.

If a role is not set, or its provider has no API key in the environment, that role falls back to its
Claude default from the table above. So with only `ANTHROPIC_API_KEY` set, AnyDive runs on Claude alone.

Model names change. Check them against the provider's current documentation before relying on them.

## Rules the loader enforces

It stops with an error when:

- The config file is not valid TOML.
- Any key in the config file has `key`, `token`, `secret` or `password` in its name. Put secrets in the
  environment instead.
- A model reference is not `provider:model`, or names an unknown provider or role.
- `max_fps`, `max_width`, `freshness_ms` or `keep_frames` is not a positive integer.
- `route_easy`, `derive_checks` or `compose_drawings` is not `true` or `false`.
- `fast_planner_targets` is not a list of names.
- `think_targets` is not a list of names.
- `max_repairs` is not a whole number of 0 or more.
- `executor_model` or `fast_planner` is not a `provider:model` string. (A valid one whose provider has
  no key is quietly turned off.)
- The executor URL does not start with `ws://` or `wss://`.
- The executor is not on loopback (`127.0.0.1`, `localhost` or `::1`) and the URL is not `wss://`, or
  `ANYDIVE_EXECUTOR_TOKEN` is unset.

## The configuration used for the G-1 browser run

The browser result in [G-1](gates/g1.md) (220/220, median burst gap 1717 ms) used Claude as planner
with the fast planner on, needing both `ANTHROPIC_API_KEY` and `OPENROUTER_API_KEY`:

```toml
[models]
judge = "openrouter:typesafe/jev-1.16"

[loop]
fast_planner = "openrouter:qwen/qwen4-35b-a3b"
max_repairs = 2
```

With only `ANTHROPIC_API_KEY`, both settings fall back: the judge to Claude, the fast planner to off.

## The model registry

Which models exist, what they accept and what they cost is data, in
[`brain/anydive/providers/models.toml`](../brain/anydive/providers/models.toml). A file
`$ANYDIVE_HOME/models.toml` in the same format is laid over it: an entry with the same `ref` replaces
the packaged one. See [Add a provider or a target](extending.md#add-a-model).

## Other environment variables

Read by other parts of AnyDive, not by the configuration loader:

| Variable | Read by | Purpose |
| --- | --- | --- |
| `ANYDIVE_EXECUTOR_BIN` | `anydive` CLI | Path to `anydive-executor`, if not in the checkout's `bin/` or on `PATH` |
| `ANYDIVE_SHIM` | macOS target, `anydive voice` | Path to `anydive-shim` |
| `ANYDIVE_BENCH_DIR` | `anydive bench` | The bench package directory, if not in the checkout |
| `ANYDIVE_CHROME` (or `CHROME`) | `anydive doctor`, `anydive executor start --target browser` | Chrome binary. The doctor checks it is a file; `executor start` passes it as `--target-opt chrome=PATH`. An explicit `--target-opt chrome=...` wins. The executor binary itself does not read it |
| `ANYDIVE_PLAN_LOG` | Fast planner | File to append each handover reason to (diagnostics) |
| `ANYDIVE_CHAIN_LOG` | Named-step executor | File to append each step's grounding and check to (diagnostics) |
| `ANYDIVE_FAST_RETURN` | Fast planner | `0` keeps Claude planning once it has taken over, instead of handing back to the fast model after a clean Claude turn |
| `ANYDIVE_HIDE_ASSERTIONS` | Loop | `1` keeps a task's assertions from the planner and only checks them at the end (the bench) |

## Files AnyDive writes

Each run gets its own directory under `$ANYDIVE_HOME/runs/` (contract C-7). See [Traces](traces.md).
The CLI keeps the state and log of each executor it started in `$ANYDIVE_HOME/executor/`.
