# ADR-0010: Executor command line, endpoints and session core rules

- Status: accepted
- Date: 2026-12-20
- Agent: A-2
- Related: D-6, D-8, C-1, C-2, C-4, C-9, C-11, ADR-0002, ADR-0007

## Context
A-3, A-4 and A-5 start, connect to and test against `anydive-executor`. They
need fixed flags, ports and endpoints. ADR-0002 leaves a few behaviours to the
executor; this records how the core resolves them.

## Decision

**Command line** (`executor/cmd/anydive-executor`):

| Flag | Default | Meaning |
| --- | --- | --- |
| `--target NAME` | required | registered target (`--list-targets` prints them) |
| `--addr HOST:PORT` | `127.0.0.1:7878` | listen address |
| `--fake-script PATH` | none | FakeScreen JSON for `--target fake` (same as `--target-opt script=PATH`) |
| `--target-opt k=v` | none | repeatable; passed to the target factory |
| `--tls-cert`, `--tls-key` | none | serve `wss://` (TLS 1.2+) |
| `--require-token` | off | demand `ANYDIVE_EXECUTOR_TOKEN` on loopback too |
| `--allow-origin URL` | none | repeatable; browser origins allowed to connect |
| `--freshness-ms` | 1500 | `stale_frame` window |
| `--default-deadline-ms` | 30000 | deadline for commands without one |
| `--capture-fps` | 10 | lowest capture rate asked of the target |
| `--log-level`, `--quiet` | info | logs go to stderr |
| `--version`, `--list-targets` | | print and exit |

A non-loopback `--addr` is refused unless both TLS files and
`ANYDIVE_EXECUTOR_TOKEN` are set; the token is then required. The token is read
from the environment only, never from a flag, and never logged. A wrong or
missing token gets the C-1 `unauthorized` error envelope, then close. Any
request carrying an `Origin` header not in `--allow-origin` gets HTTP 403
(no cross-site WebSocket use from a web page).

**Endpoints:** `/v0/session` (C-1) and `/v0/metrics` (JSON: the live
session's, else the last session's, C-11 counters and timing distributions,
same auth rules). Each session's summary is also logged at session end.

**Exit:** SIGINT, SIGTERM and SIGHUP stop the session with `stop` reason
`shutdown`, release all input and close the target.

**Core rules beyond ADR-0002:**
- Held keys are tracked per process, not per session, because the target
  outlives sessions. `held_modifiers` is that set.
- ReleaseAll runs on: stop, disconnect, scripted drop, takeover, shutdown,
  any session or server goroutine panic, and after an input command that was
  cancelled or failed with `target_error` (its result then reports the
  released state). Session end waits up to 5 s for a running target call to
  return before releasing, and releases again if it returns later. A failed
  ReleaseAll is retried twice, then logged as an error.
- Target panics are recovered and become `failed/target_error`.
- No message follows `stop`. The executor pings every 10 s; no message or
  pong for 30 s ends the session as a disconnect.
- A ready `inspect` with a region but no `based_on_frame` is accepted and
  mapped through the latest frame, without the freshness checks. The schema
  requires `based_on_frame` there; the conformance kit omits it.
- Logs carry error codes and types, never command text, readback content,
  panic values or tokens.

## Consequences
A-3 and A-4 only register a factory and add one import line to
`executor/cmd/anydive-executor/targets.go`. A-5 connects to
`ws://127.0.0.1:7878/v0/session` by default. Changing a default or a flag name
needs a new ADR; adding flags does not.
