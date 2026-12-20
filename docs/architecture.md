# Architecture

AnyDive has three layers: surfaces that take an instruction, a brain that decides what to do, and an
executor that sees the screen and moves the mouse and keyboard. The brain and the executor are separate
processes and talk over one WebSocket protocol.

> **Status.** The contracts, generated types, mocks and conformance kit have merged. The executor, the
> targets, the brain loop and the surfaces are being built. This page describes the design; each section
> says what exists today.

## Components

```mermaid
flowchart TB
  subgraph Surfaces["Surfaces (Python)"]
    CLI["Command-line tool<br/>anydive run, doctor, trace"]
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

| Component | Language | Does | Status |
| --- | --- | --- | --- |
| Executor core | Go | Runs one session: queue, freshness and revision checks, takeover pause, timing | In progress |
| macOS target | Go and Swift | Screen capture, input, accessibility readback, overlay, stop key | In progress |
| Browser target | Go | Headless Chromium through the Chrome DevTools Protocol, DOM readback, container image | In progress |
| Agent loop and planner | Python | Asks the planner for the next batch of commands, sends them, tracks revisions | In progress |
| Providers, router, judge | Python | Model adapters for Anthropic and OpenRouter, per-step model choice, second-model judge | Planned |
| Safety gate | Python | Policy file, approvals, allowlists, risk check | Planned |
| Trace and verify | Python | Run store, readback oracles, evidence export | Planned |
| Surfaces | Python | `anydive` command, MCP server, Claude Code plugin | Planned |
| Bench | Python | Task suite, runner, metrics | In progress |
| Contracts, mocks, conformance kit | JSON Schema, Go, Python | The shared interfaces and the tools that test against them | Merged |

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

- [Handover](handover/handover.md): mission, decisions (D-n), repo layout and owners.
- [Design reference](handover/design-reference.md): the reasoning behind the loop, latency budget,
  routing, executor policies and safety controls.
- [Provenance](provenance.md): what AnyDive is built from.
