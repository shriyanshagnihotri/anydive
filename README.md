<p align="center">
  <img src="assets/brand/header.png" alt="AnyDive: operate desktop and browser apps from a text instruction" width="800">
</p>

AnyDive is an open-source agent that operates desktop and browser apps from a text instruction, with any
capable model behind it. It is designed to plan several actions per model turn, check each step
independently of the model that acted, and record a trace of every run.

## Status

**Pre-release. AnyDive cannot run a task yet.** Version 0.1 is being built in the open.

What exists on `main` today:

- The contracts every component builds against: the wire protocol, command set, result codes and trace
  schema in [`proto/`](proto/README.md), with generated Go, Python and Swift types.
- A mock executor, a mock brain and a conformance kit that checks an executor against the protocol.
- The configuration loader ([Configuration](docs/configuration.md)).

Being built now: the executor, the macOS and browser targets, the agent loop with a Claude planner, and
the bench harness. After that: model routing, the safety gate, traces and verification, and the
command-line tool and MCP server. Progress is on the [status board](docs/status/README.md).

## Quick start

> **Coming in 0.1.** None of the commands in this section work yet. They are placeholders that will be
> filled in, and tested, as the components merge.

<!-- TODO(A-11): replace with tested steps once A-2, A-3, A-4, A-5 and A-10 merge. -->

### macOS

Planned: install, grant screen recording and accessibility permission to the executor, set
`ANTHROPIC_API_KEY`, then run one instruction with the `anydive` command.

### Browser in a container

Planned: start the executor and a headless Chromium in a container, point the brain at it, and run one
instruction against a web page.

### What you can run today

Contributors can build and test what has merged:

```sh
make setup        # needs Go, uv, and Swift on macOS
make test
make conformance  # the conformance kit against the mock executor
```

See the [contributor guide](docs/contributing.md).

## Safety

AnyDive moves a real mouse and keyboard, so safety is enforced by local code, not left to the model.
The design for 0.1:

- A policy file decides which apps and domains a run may touch, and which actions need a human to approve.
  A timeout is a deny.
- Text on the screen is treated as data. It can never change the policy or approve an action.
- Touching the mouse or keyboard pauses the agent; a stop key ends the run.
- The agent never types passwords or keys.
- Frames stay in memory and are discarded unless you turn recording on.
- No telemetry, no accounts, no hosted service.

The safety gate has not merged yet. Until it has, do not point AnyDive at anything you care about. More in
[Policy and safety](docs/policy.md).

## Model support

Planned for 0.1. Nothing below has been benchmarked yet; the [bench](docs/bench.md) will report speed,
success and cost per model.

| Provider | How | Role | State |
| --- | --- | --- | --- |
| Anthropic (Claude) | Anthropic API, with its computer use tool | Planner, and the default for every role | Planned |
| Models on OpenRouter, for example Qwen | OpenRouter's OpenAI-compatible API | Cheaper steps, second-model judge | Planned |
| OpenAI | OpenAI API | Optional, off by default | Planned |

Models are chosen per role in `anydive.toml` as `provider:model`. With only `ANTHROPIC_API_KEY` set,
every role uses Claude. See [Configuration](docs/configuration.md).

## Documentation

- [Architecture](docs/architecture.md): components and one run end to end.
- [Configuration](docs/configuration.md): environment variables and `anydive.toml`.
- [Contracts](docs/contracts.md): the shared interfaces and how to change them.
- [Contributor guide](docs/contributing.md): setup, path ownership, pull requests.
- [Provenance](docs/provenance.md): what AnyDive is built from, and what it deliberately does not use.
- [All docs](docs/README.md).

## Provenance

AnyDive is an independent project, built from public material and its own protocol. It is not
affiliated with or compatible with OpenAI's Skydive, and no code from clients of Skydive's private
protocol is used. See [Provenance](docs/provenance.md).

## Licence

[Apache 2.0](LICENSE). Third-party components are listed in [`THIRD_PARTY.md`](THIRD_PARTY.md).
