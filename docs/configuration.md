# Configuration

AnyDive reads its settings from environment variables and from one optional TOML file. This page
documents contract C-9 as implemented in
[`brain/anydive/config.py`](../brain/anydive/config.py).

> **Status.** The loader is merged. The components that use each setting (the loop, the providers, the
> safety gate, the trace store) are still being built, so today nothing acts on these values yet.

<!-- TODO(A-11): note which component consumes each setting as A-5, A-6, A-7, A-8 and A-10 merge. -->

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

## The config file

`$ANYDIVE_HOME/anydive.toml`. Every key is optional. This example shows the defaults, except for the two
OpenRouter models:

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
| `loop.freshness_ms` | `1500` | Freshness window in milliseconds. A command based on an older frame is rejected as `stale_frame` (C-3) |
| `loop.keep_frames` | `3` | Number of recent frames the loop keeps. Its exact use is defined by the brain loop (pending A-5) |
| `loop.route_easy` | `false` | Send easy steps to `models.easy` (ADR-0016). An easy step is one right after a planner turn whose actions all succeeded. When `easy` is on another provider than the planner, each easy step gets a fresh conversation and may make at most one named click followed by typing or a key |
| `loop.executor_model` | unset | Fast executor model (ADR-0017), e.g. `openrouter:qwen/qwen4-35b-a3b`. When set and the planner is Claude, Claude may name up to 6 steps in one `plan_steps` call; each is grounded from a DOM readback by its label (the model points at it only when no node carries the label), acted on and checked by readback before the next. Any doubt stops the chain and returns to Claude. Unset, or without that provider's key: off. Turns `route_easy` off |
| `loop.fast_planner` | unset | Fast planner (ADR-0018), e.g. `openrouter:qwen/qwen4-35b-a3b`. When set and the planner is Claude, the fast model plans first with named steps (`plan_steps`), each grounded and checked by readback; Claude takes over on a chain break, a refused or invalid plan, no screen change, or turns without progress. The fast model cannot finish: its `done` is checked against the task's assertions, or confirmed by Claude when there are none. Also serves as the executor model when `loop.executor_model` is unset. Unset, or without that provider's key: off |
| `loop.max_repairs` | `2` | Verify-and-repair at done (ADR-0019). When the planner declares the task done, the checks run first; if one fails or stays unknown, Claude gets the failing checks with the newest frame and readback and makes repair turns, up to this many times. Out of repairs: the run fails with "verification failed after N repairs". `0` turns it off: the end check decides, as before |
| `loop.derive_checks` | `true` | With no assertions given, Claude derives 1-3 success criteria (`text_visible`, `element_state`, `url_is`, `file_exists`) from the instruction at run start, alongside the first planner turn (ADR-0019). A derived criterion that does not pass goes to the judge, then to one Claude confirm against the instruction, before a repair |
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
- `route_easy` is not `true` or `false`.
- The executor URL does not start with `ws://` or `wss://`.
- The executor is not on loopback (`127.0.0.1`, `localhost` or `::1`) and the URL is not `wss://`, or
  `ANYDIVE_EXECUTOR_TOKEN` is unset.

## Files AnyDive writes

Each run gets its own directory under `$ANYDIVE_HOME/runs/` (contract C-7). See [Traces](traces.md).
