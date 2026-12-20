# ADR-0009: Brain loop, Claude planner mapping and the `run_task` entry point

- Status: accepted
- Date: 2026-12-20
- Agent: A-5
- Related: C-1, C-2, C-6, C-7, C-9, C-11, D-7, ADR-0002, ADR-0004, ADR-0008, RFC 0001

## Context
A-5 builds the loop that connects a model to an executor. Several choices touch other agents: where
the Anthropic provider lives (A-6 owns `providers/`), how computer use calls map to C-2, how
context is kept within the image and caching rules, what A-9's live driver and A-10's CLI call, and
what a run's outcome means. Facts checked against Anthropic's docs on 2026-12-20:

- the tool is `computer_toolset_20260801`, with no beta header;
- every `tool_result` echoes `toolset_name: "computer"`;
- after a failed call, every later call must get exactly
  `Not executed: an earlier computer action in this turn failed.`;
- every `tool_use` must be answered;
- images are not downscaled by the API (long edge ≤ 2576 px, ≤ 4784 visual tokens);
- the docs advise against pruning old screenshots client-side with preserved thinking.

## Decision

**Provider location.** The Anthropic provider is `anydive.planner.anthropic.AnthropicProvider`.
`providers/` stays A-6's. A-6 may re-export or replace it behind the same C-6 `Provider` protocol.

**Tools.** The planner sends the toolset with `left_mouse_down` and `left_mouse_up` disabled. It
adds three custom tools:
- `inspect` maps to C-2 `inspect`;
- `launch` maps to `launch`;
- `finish {outcome: done|impossible, reason}` maps to the C-2 `stop` declaration.

**Mapping rules (`planner/mapping.py`).**
- Coordinates are pixels of the frame Claude was shown, and frames are sent unscaled (D-7). Pick
  the capture `max_width` so frames fit the image limits.
- `based_on_frame` is set on pointer commands, scrolls and region inspects.
- Scrolling moves 100 px per scroll click; a positive `dy` scrolls down.
- Modifiers on drag and scroll are sent as `hold` … `release`.
- `key` names are converted from xdotool to W3C names.
- Waits are split into pieces of at most 10 s.
- `zoom` becomes a still `inspect` of the region.
- `screenshot` and `cursor_position` are answered from the newest frame and the tracked cursor.

**Announce early (RFC 0001).** A call is announced when its `tool_use` block opens, but only if
its first command is fixed by the tool name: clicks, `mouse_move`, `type`, `key`, `wait`, `zoom`,
`launch` and `finish`. Calls whose first command depends on the input are sent ready without
announcing: drags, scrolls, `hold_key` and the custom `inspect`. This keeps the announced form
equal to the ready form in every field except args. A call that cannot be mapped withdraws its
announcement and drops the rest of the batch. The loop withdraws any announced command left over
from a cancelled turn, so the executor queue never blocks.

**Context (`planner/context.py`).** The conversation is append-only within an epoch. A new frame
is appended only when its hash changed. A new epoch starts:
- on the first turn;
- when the revision changes;
- after an interrupted turn, a takeover or a reconnect;
- when the image budget (default 12) runs out.

A new epoch holds the task, a running summary of at most 40 lines and the last 3 distinct frames,
and replays no thinking. Prompt caching uses a breakpoint on the system prompt plus automatic
caching of the conversation.

**Loop semantics (`loop/agent.py`).**
- A step is one model turn.
- A new instruction raises the revision and cancels the turn.
- A takeover cancels the turn. The loop then waits for a quiet period (2 s), sends `resume` with
  revision + 1 and starts a new epoch. The stop key aborts the run.
- A disconnect reconnects with `ReconnectPolicy`, re-declares the revision and starts a new epoch.
- The loop waits up to 60 s for results. A missing result is reported to the model as "no result".
  The `finish` declaration waits up to 30 s.
- After acting, the loop waits up to 0.4 s for a newer frame (settle).
- The run stops on `finish`, a budget (steps, minutes, USD), three model errors in a row, three
  turns in a row without a tool call, a refusal, or a lost executor.

**Outcome.**
- `success` means the planner called `finish done` and no oracle check returned `fail`.
- `verified` is reported separately. It is true only when every assertion was checked and passed,
  so with the W-1 `UnknownOracle` it is always false. A-9 judges tasks itself (ADR-0008).

**Entry point.** The bench's live driver and A-10's CLI call one function, which A-9's live driver
expects (ADR-0008):

```
anydive.loop.run_task(instruction, config=None, *, executor_url=None, model=None,
    target="macos", budgets=None, assertions=(), run_id=None, trace_path=None, trace=None,
    start_url=None, time_limit_s=None, max_steps=None, provider=None, gate=None, oracle=None,
    router=None, timings=None, reconnect=None, interactive=True) -> RunOutcome
```

- `RunOutcome` carries `outcome` (the C-7 run outcome), `reason`, `steps`, `verified`, `checks`,
  `metrics` (C-11), `burst_gap_ms` and `first_action_ms` (medians), `reconnects` and `takeovers`.
- The trace goes through C-6 `TraceSink` behind a non-blocking queue.
- Metrics follow ADR-0008's rules.

## Consequences
- A-9 can call `run_task` directly.
- A-6 can swap the provider without touching the planner.
- A-7's gate decides on ready commands. Deny and timeout withdraw the command, which halts its
  batch. Ask uses `approval.request` when the run is interactive and is a deny in CI.
- A-8's oracle runs once at `finish done`.
- Undo: the mapping and the announce set live in one table each in `planner/mapping.py`.
