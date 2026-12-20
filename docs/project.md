# Project plan and decisions

AnyDive 0.1 was planned in an internal build handover: the brief that the build agents worked from.
That handover is kept privately and is not published. This page is the public summary of what the other
docs rely on from it: the decisions, the risks with their stop criteria, and the gates.

## IDs

Commits, pull requests, code comments and docs cite these IDs.

| Prefix | Meaning | Where |
| --- | --- | --- |
| D-n | A decision fixed for version 0.1. Reopened only by the owner | [Decisions](#decisions) |
| C-n | A contract: schema, interface or file format | [Contracts](contracts.md) |
| A-n | A build agent (a Claude Code session with one brief) or the area it owns | [Status board](status/README.md), [`CODEOWNERS`](../CODEOWNERS) |
| W-n | A build wave. W-0 scaffold and contracts, W-1 core components, W-2 the components that build on them | [Gates](#gates) |
| G-n | A gate that ends a wave | [Gates](#gates) |
| R-n | A risk with its stop criterion or response | [Risks](#risks-and-stop-criteria) |
| ADR-n | An architecture decision record | [`docs/adr/`](adr/0001-record-handover-decisions.md) |
| RFC n | A proposed or accepted contract change | [`proto/rfcs/`](../proto/rfcs/README.md) |

Older records also cite DR-n (design reasoning), F-n (findings) and S-n (sources). Those were sections
of the internal handover and are not published.

## Scope of 0.1

In scope: macOS apps and a Chromium browser through one command schema; a planner loop on Claude that
returns several actions per turn; a model-agnostic provider layer; a safety gate with approvals,
allowlists, capture exclusions and a stop key; readback-based verification and a trace of every run; a
command-line tool, an MCP server and a Claude Code plugin; a bench that reports speed, success and cost
per model.

Later: a small local action model for pointer control, spoken replies, replay of recorded runs as
scripts, and Windows, Linux, Android and iOS targets.

Not goals: any dependency on a single model vendor; telemetry, accounts or a hosted service; code, data
or credentials from any employer or customer.

## Decisions

| ID | Decision | Outcome |
| --- | --- | --- |
| D-1 | Clean room | AnyDive is an original design built from public descriptions. It uses no Skydive or ChatGPT endpoint and copies no wire format, and no contributor reads, fetches or copies code from clients of OpenAI's private Skydive protocol. Its protocol (C-1) is its own. See [Provenance](provenance.md) |
| D-2 | Licences | AnyDive is Apache 2.0. Third-party code is accepted under MIT, BSD or Apache 2.0 and listed in [`THIRD_PARTY.md`](../THIRD_PARTY.md). On 2026-12-21 the owner also accepted typing-extensions (PSF-2.0), a transitive dependency of pydantic and the Anthropic SDK |
| D-3 | Three languages | Go for the executor, Swift for the macOS helper and overlay, Python for the brain, safety, traces, CLI and MCP server |
| D-4 | Claude directly | Claude is called on Anthropic's API, with the computer use toolset, streaming and prompt caching |
| D-5 | Other models | Other models go through OpenRouter's OpenAI-compatible API. OpenAI models are an optional provider, off by default |
| D-6 | A dumb executor | The executor makes no decisions and holds no model keys. The brain never touches the device |
| D-7 | Frame coordinates | Coordinates on the wire are frame pixels. The executor maps them to the display, including Retina scaling |
| D-8 | Strict order | Commands run in order, only when marked ready. A failure rejects the rest of the batch |
| D-9 | Local safety | Safety is enforced in local code. Model-side safeguards are a second layer |
| D-10 | Independent checks | The actor is never the sole judge of its own result. Verification uses readback or a second model |
| D-11 | Frames in memory | Frames and audio stay in memory and are discarded unless a run opts into recording |
| D-12 | No secrets in the repo | Keys come only from the environment variables listed in C-9 |
| D-13 | Monorepo with path ownership | One repo, one owner per path ([`CODEOWNERS`](../CODEOWNERS), [Contributor guide](contributing.md#path-ownership)) |
| D-14 | Versioned contracts | Every contract change goes through a short RFC ([Contract RFCs](../proto/rfcs/README.md)) |
| D-15 | No voice in 0.1 | Reversed by [ADR-0014](adr/0014-voice-in-0-1.md): on-device voice input ships in 0.1 on macOS 26 and later. The local action model is still left out |

How the decisions were adopted in the repo is in [ADR-0001](adr/0001-record-handover-decisions.md).

## Risks and stop criteria

R-1 and R-2 have numeric stop criteria, checked at G-1 and again at G-2.

| ID | Risk | Stop criterion or response |
| --- | --- | --- |
| R-1 | Too slow to feel interactive | Stop if the median gap between action bursts in Claude batch mode is over 2.0 s on the bench suite |
| R-2 | Too unreliable to be useful | Stop if task success on the bench suite is under 70 %, or if the same task fails more than 2 times in 10. The 70 % is a starting threshold, not a measured baseline |
| R-3 | Prompt injection through screen content | No red-team case may execute a blocked action. A failure blocks release |
| R-4 | Contract churn stalls parallel work | More than two breaking changes after G-0 trigger a contract review with the owner |
| R-5 | macOS permissions and signing block contributors | The helper runs unsigned in development with documented permission steps. Signing is a release task |
| R-6 | A model vendor ships native real-time computer use | The provider layer absorbs it as a new planner or actor. No speed tricks that a streaming model would make obsolete before 0.1 |
| R-7 | Similarity to another product draws a legal complaint | D-1, an original protocol, and a provenance note. The plan called for a legal opinion before going public. On 2026-12-21 the owner chose instead to publish AnyDive as an educational project with a disclaimer ([Provenance](provenance.md#decision-on-r-7-2026-12-21)) |
| R-8 | Screen content leaks into the repo or logs | Fixtures are synthetic. Trace export redacts by default. CI fails on images outside `assets/`, `bench/fixtures/` and `docs/` |

## Gates

| Gate | Passes when | Report |
| --- | --- | --- |
| G-0 | CI is green. Types generate for Go, Python and Swift. The mock brain completes a scripted session against the mock executor. The conformance kit runs, and fails correctly against a deliberately broken mock | [G-0](gates/g0.md) |
| G-1 | On macOS, "open TextEdit, type a sentence, save the file" passes with Claude in batch mode. In the browser container, a multi-field web form is filled and submitted. Both runs produce timing for every stage. The executor passes the full conformance kit on both targets | [G-1](gates/g1.md) |
| G-2 | The bench suite runs with at least two providers. No red-team case executes a blocked action. Every run writes a complete trace. `anydive run` and the MCP tools work from a clean install following the README. R-1 and R-2 are evaluated and recorded | [G-2](gates/g2.md) |

If R-1 or R-2 fails at G-1, work stops and the result goes to the owner before the next wave.

## Contracts

The eleven contracts, C-1 to C-11, and where each is defined, are listed in [Contracts](contracts.md).
