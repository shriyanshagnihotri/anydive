# ADR-0017: Fast executor for named steps

- Status: accepted (opt-in; not the default)
- Date: 2026-12-20
- Agent: A-6
- Related: R-1, R-2, C-6, C-7, C-9, C-11, ADR-0016

## Context
ADR-0016 found that Claude's time to first token, about 1.8 s, is the floor for one Claude turn.
The owner kept R-1 at 2.0 s and asked for fewer Claude turns on the critical path:
- Claude names several steps at once.
- A fast model only carries them out.
- Each step is checked against the screen before the next one, with no model call.

## Decision
1. **`plan_steps`, a planner-internal tool (C-6, no executor contract change).**
   - Claude may name up to 6 steps in one call. Each step is `click`, `type` or `press`.
   - A step names one control by its visible label. It can add a role and a `near` text to tell
     same-named controls apart.
   - A step may give one `expect`: `text_visible`, `url_contains` (RFC 0004 readback URL),
     `value` or `checked`.
   - `plan_steps` must be alone in its response. Claude alone finishes, and the three-refusal
     guard is unchanged.
2. **Grounding: DOM first, the model as fallback.**
   - The runner finds the control in a DOM readback filtered by the label.
   - Scoring: exact label, then role, then fields for typing and clickable roles for clicks.
     Disabled controls lose. Of nested matches, the innermost is kept.
   - A tie stops the chain as `ambiguous` unless `near` resolves it.
   - An off-screen control is scrolled into view first.
   - Only when no node carries the label does the executor model (`qwen4-35b-a3b`, 0–1000
     coordinates) point at it on the newest frame. That model cannot choose, skip, inspect,
     wait or finish.
   - A readback of the hit target must then contain the label, otherwise the chain stops as
     `hit_mismatch`. This guards against the model clicking something else.
3. **Check every step by readback, not by a model.**
   - The runner polls until the `expect` holds, for up to 2.5 s.
   - A `type` step with no `expect` checks the field's value.
   - Any doubt stops the chain: not found, ambiguous, off screen, hit mismatch, a failed action,
     a failed check or a failed readback.
   - The report becomes the tool result of `plan_steps` on Claude's next turn, next to the new
     screenshot. It lists each step, the stop reason and the evidence (e.g. the visible text).
4. **Chain commands are ordinary commands.**
   - They go through the loop's gate, trace and overlay, with call id `plan_steps`.
   - Their results are recorded like any other, so C-11 counts them.
5. **Settle until a post-change frame.**
   - In the first smoke run, Claude planned from a frame captured before the chain's last
     click, and its next click was rejected as `stale_frame`.
   - The settle now keeps waiting, for up to 3 × `settle_s`, until a frame captured after the
     turn's last screen-changing command arrives.
   - This applies to every turn, so both bench arms below include it.
6. **Config (C-9, additive).** `[loop] executor_model = "provider:model"`.
   - Off when unset, or when that provider has no key.
   - It needs a Claude planner and turns `route_easy` off.
   - **It stays off by default**, because the R-1 bar was not met (see below).
7. **Speculative overlap (point 4 of the brief) was not built.**
   - A chain runs in about 23 ms per step (median), so there is no tail to overlap with Claude's
     next call.
   - The only window is the 0.3 s between a chain's end and the next request.

## Measurements
Setup:
- Browser suite, 22 tasks, `--repeat 2`, Claude Sonnet 5.5, Jev judge.
- Same executor build and same snapshot, so both arms include the settle change.
- `url_is` works, so all 22 tasks count.

| Arm | Success | Median burst_gap | First action | Claude calls/task (mean) | Wall s/task (mean) | USD/run |
| --- | --- | --- | --- | --- | --- | --- |
| Claude only | 42/44 (95%) | 2649 ms | 2212 ms | 4.32 | 11.8 | 0.0345 |
| Claude + named steps | 44/44 (100%) | 2555 ms | 2359 ms | 3.64 | 9.5 | 0.0265 |

- Claude-only failures: `catalog-wishlist-two` failed 2 of 2. In the chain arm, no task failed
  more than 0 of 2 (R-2 passes).
- Use of named steps:
  - 38 chains in 21 of 44 runs.
  - 2.34 steps per chain on average (median 2); 89 steps planned, 89 done.
- Chain breaks: none (38 ok). The stop paths are covered by unit tests only.
- Grounding: 89 of 89 steps from the DOM, 0 from the model. On the browser target, the executor
  model was never needed.
- Gaps: 64 burst gaps in the chain arm against 92 in the Claude-only arm.
  - The gaps that remain are Claude turns.
  - Between a turn's end and the next request: 320 ms after a chain, 111 ms after an ordinary
    turn.
  - Time to first token: median 1837 ms.

## Consequences
- **R-1 is not met: 2555 ms against 2.0 s.**
  - A chain folds several steps into one burst, but the next burst still waits for a whole
    Claude turn: dead time, 1.84 s to the first token, then generation.
  - Fewer Claude turns cut wall time per task by 19%, Claude calls by 16% and cost by 23%. They
    cannot push the gap per Claude turn below Claude's own latency.
  - Getting to 2.0 s needs a faster first token or bursts that do not wait for Claude at all.
- **R-2 is not hurt:** success was 100% against 95% on the same run.
- `executor_model` stays opt-in.
  - It is better than Claude alone on success, wall time and cost.
  - Making it the default is the owner's call on those grounds, not on R-1.
- The executor model is a fallback that the browser suite did not exercise. Targets without DOM
  labels, such as canvas or icon-only controls, would rely on it; that needs its own measurement.
