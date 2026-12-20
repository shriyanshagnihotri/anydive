# ADR-0020: Surfaces: CLI, MCP server and Claude Code plugin

- Status: accepted
- Date: 2026-12-20
- Agent: A-10
- Related: C-6, C-7, C-8, C-9, C-10, ADR-0009, ADR-0012

## Context
C-10 asks for one CLI (`anydive`), an MCP server with six tools and a Claude Code plugin. All
three must reuse `run_task` (A-5), the trace API (A-8) and the policy engine (A-7) rather than
rebuild them, and `loop/agent.py` must not change.

## Decisions
1. **Live output comes from the trace.** The CLI opens the run's SQLite sink
   (`SqliteTraceSink.for_run`) itself and passes `run_task` a tee sink that also feeds
   listeners (the terminal printer, MCP progress). No loop change is needed.
2. **Exit codes** (`anydive.cli.codes`): 0 success, 1 failure (or a failed doctor check),
   2 usage (bad flags, assertions, policy file, unknown run), 3 executor unreachable or run
   error, 4 impossible, 5 aborted, 130 interrupted.
3. **Approvals without an overlay (A-10.6).** `ApprovingGate(inner, approver)` turns the inner
   gate's `ask` into a prompt from an `Approver` (`anydive.cli.approval`); `TerminalApprover`
   reads y/N from the TTY with a timeout. A timeout or error is a deny (C-8). It applies only
   to interactive runs; `ci` mode keeps ask-means-deny. `--approve auto` uses the terminal on
   the browser target and the overlay on macOS.
4. **Policy is a pass-through.** `--policy` goes to `anydive.safety.load_gate(path, mode=)`
   (A-7). Without the engine, no `--policy` means allow-all and a `--policy` is a usage error.
5. **MCP server is hand-rolled** newline-delimited JSON-RPC 2.0 on stdio (no SDK in
   `uv.lock`). It supports protocol versions 2025-11-25 back to 2024-11-05, progress
   notifications, cancellation and `structuredContent`. MCP runs are never interactive, so
   `ask` is a deny. Results are short and capped (traces at 24 000 characters); frames are
   never returned unless `observe` is asked for an image.
6. **Traces go through A-8's API only**: `list_runs`, `show_run`, `write_jsonl`,
   `export_events`, `export_html`, `resolve_run`. Exports are redacted by default.

## Consequences
- `--record` cannot tee: `run_task` installs A-8.2's frame recorder only on the store it
  creates. A recorded CLI run therefore shows no live steps, and terminal answers are not
  echoed as extra approval rows (the loop's gate row is still written). An additive
  `run_task(listeners=...)` or a recorder hook for a caller's sink would remove this.
- A terminal deny produces two rows: the surface's (`by=terminal`) and the loop's policy row.

## Addendum 2026-12-20 (A-8): both consequences above are resolved
- `run_task(recorder=...)` takes a frame recorder for a caller's own sink (a supplied
  `SqliteTraceSink` with a recorder is used without it). The runner always opens the run's store,
  with `record` when `--record` is given, tees it and passes `store.recorder`, so recorded runs
  keep live steps and surface approval rows.
- The runner wraps its sink in `anydive.trace.OneApprovalPerCommand`: the first approval row per
  command is the decision. The surface writes its row (`by=terminal` or `timeout`) before its
  gate returns, so the loop's later policy row for the same deny is dropped. The cleaner seam
  fix, a deciding party on `GateDecision` with the loop writing the only row, belongs to the
  A-7 gate and approver work and to `loop/agent.py`.
