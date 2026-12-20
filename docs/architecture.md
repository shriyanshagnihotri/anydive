# Architecture

AnyDive has three layers: surfaces that take an instruction, a brain that decides what to do, and an
executor that sees the screen and moves the mouse and keyboard. The brain and the executor are separate
processes and talk over one WebSocket protocol.

Everything on this page has merged on `main`. The browser half of gate G-1 passed, and the macOS half
has its evidence run: TextEdit 10/10 with Claude and 10/10 with the fast planner. R-1 could not be
measured on that one-burst task; the long macOS suite waits for a live run (see [G-1](gates/g1.md)).

## Components

```mermaid
flowchart TB
  subgraph Surfaces["Surfaces (Python)"]
    CLI["Command-line tool<br/>anydive run, doctor, trace, voice"]
    MCP["MCP server and Claude Code plugin<br/>tools for other agents"]
    BENCH["Bench harness<br/>speed, success, cost per model"]
  end
  subgraph Brain["Brain (Python)"]
    LOOP["Agent loop and Claude planner<br/>streamed batches, revisions, context pruning"]
    ROUTER["Providers, router, judge<br/>Anthropic, OpenRouter, per-step routing"]
    SAFETY["Safety gate<br/>policy, approvals, allowlists, risk check"]
    TRACE["Trace and verify<br/>run store, oracles, evidence"]
  end
  WIRE{{"Wire protocol over WebSocket (C-1)"}}
  subgraph Executor["Executor (Go, with a Swift shim on macOS)"]
    CORE["Executor core<br/>queue, freshness, takeover"]
    MAC["macOS target<br/>capture, input, accessibility, overlay, stop key"]
    WEB["Browser target<br/>Chromium over CDP, DOM readback"]
  end
  Surfaces --> Brain
  Brain <--> WIRE
  WIRE <--> Executor
```

| Component | Language | Code | Does |
| --- | --- | --- | --- |
| Executor core | Go | `executor/` | Runs one session: queue, freshness and revision checks, takeover pause, timing |
| macOS target | Go and Swift | `executor/targets/macos/`, `shims/macos/` | Capture on several displays, following the action window; input; accessibility readback; overlay; stop key; voice helper ([page](targets/macos.md)) |
| Browser target | Go | `executor/targets/browser/`, `docker/executor-browser/` | Chromium over the DevTools Protocol; DOM, text and URL readback; container image ([page](targets/browser.md)) |
| Agent loop and planners | Python | `brain/anydive/loop/`, `brain/anydive/planner/`, `brain/anydive/chain/` | Streams batches from the planner to the executor, tracks revisions, verifies and repairs at done |
| Providers, router, judge | Python | `brain/anydive/providers/`, `router/`, `judge/` | Anthropic and OpenRouter adapters, model registry, per-step routing, second-model judge |
| Safety gate | Python | `brain/anydive/safety/`, `policy/`, `tests/redteam/` | Policy files, approvals, hand-offs, secret detection, risk check ([page](policy.md)) |
| Trace and verify | Python | `brain/anydive/trace/`, `verify/` | SQLite run store, recording, redacted export, HTML report, readback oracles ([page](traces.md)) |
| Voice | Python and Swift | `brain/anydive/voice/`, `anydive-shim --voice` | Push-to-talk and the ⌥Space prompt, transcribed on the Mac (macOS 26 or later) |
| Surfaces | Python | `brain/anydive/cli/`, `mcp/`, `plugin/` | `anydive` command, MCP server, Claude Code plugin ([CLI](cli.md)) |
| Bench | Python | `bench/` | Task suite, runner, metrics, reports ([page](bench.md)) |
| Contracts, mocks, conformance kit | JSON Schema, Go, Python | `proto/`, `mocks/`, `tests/conformance/` | The shared interfaces and the tools that test against them ([page](contracts.md)) |

## Planners

The planner decides the next commands from the newest frames and readback.

- **Claude** (the default) uses Anthropic's computer use tools, streams each command as soon as it is
  complete, and may batch several per turn.
- **Named steps** (`[loop] executor_model`, ADR-0017): Claude names up to six steps on labelled
  controls in one call; each is located from a DOM readback by its label, carried out, and checked by
  readback before the next. Any doubt hands control back to Claude.
- **Fast planner** (`[loop] fast_planner`, ADR-0018): a fast model, such as Qwen4, plans with named
  steps, and Claude takes over when a step cannot be grounded or checked, the plan is invalid, the
  screen does not change, or progress stalls. The fast model cannot finish a task on its own word.
- **Verify and repair** (`[loop] max_repairs`, ADR-0019): when the planner says the task is done, the
  checks run first. If one fails, Claude gets the failing checks and makes repair turns. With no
  assertions given, Claude derives a few success checks from the instruction (`[loop] derive_checks`).
- **Judge**: checks that readback cannot decide go to a second model, preferably of another family,
  such as the Jev judge on OpenRouter's Decisions API.

Other models run through the generic planner. See [Configuration](configuration.md) for the keys.

## Two rules that shape everything

- **The executor makes no decisions and holds no model keys. The brain never touches the device** (D-6).
  The trusted part that moves your mouse is small and can be tested without any model.
- **Safety is enforced in local code** (D-9). A model's own safeguards are a second layer, because a
  model can be wrong or manipulated.

## One run, end to end

1. A surface (the command-line tool or the MCP server) submits an instruction to the brain.
2. The executor sends a frame whenever the screen changes.
3. The loop asks the planner for the next batch of commands. The router picks the model.
4. Each proposed command passes the safety gate. Risky ones wait for a human to approve.
5. Ready commands go to the executor. It checks that each command is based on a recent frame and the
   current instruction, runs them strictly in order, and returns one result per command. A failure
   rejects the rest of the batch (D-8).
6. The loop asks an oracle to verify the step, by reading the screen state back through an `inspect`
   command. The model that acted is never the only judge of its own result (D-10).
7. Every frame reference, command, result, approval and check is written to the run's trace.

Frames are kept in memory and discarded unless a run opts into recording (D-11).

## Where they run

| | On your machine | Headless |
| --- | --- | --- |
| Executor | Local process with screen recording and accessibility permission | Container with headless Chromium |
| Brain | Local process, connects over `ws://127.0.0.1` | Process next to the executor, connects over TLS with a token |
| Planner | Anthropic API | Same |
| Other models | OpenRouter, optional | Same |
| Traces | `$ANYDIVE_HOME/runs/` | Same, exported per run |

A non-loopback executor requires `wss://` and a token. See [Configuration](configuration.md).

## Coordinates

Coordinates on the wire are frame pixels. The executor maps them to the display, including Retina
scaling (D-7), so the brain never needs to know the display's scale.

## Contracts

Components meet only through versioned contracts, C-1 to C-11. See [Contracts](contracts.md).

## Further reading

- [Project plan and decisions](project.md): scope, decisions (D-n), risks and gates.
- [Decision records](adr/0001-record-handover-decisions.md) in `docs/adr/`: the reasoning behind the
  loop, routing, executor behaviour and safety controls, one decision per file.
- [Provenance](provenance.md): what AnyDive is built from.
