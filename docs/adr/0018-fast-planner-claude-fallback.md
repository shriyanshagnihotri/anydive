# ADR-0018: Fast planner first, Claude on doubt

- Status: accepted (opt-in; not the default)
- Date: 2026-12-20
- Agent: A-6
- Related: R-1, R-2, C-6, C-7, C-9, C-11, ADR-0016, ADR-0017, ADR-0019

## Context
ADR-0017 left R-1 at 2555 ms: every gap that remained was a whole Claude turn, and Claude's
time to first token (about 1.6-2.0 s) is a floor for that. The owner kept R-1 at 2.0 s and chose:
a fast model plans, and Claude takes over when a step fails.

## Decision
1. **Two planners in one (`FastFirstPlanner`).**
   - **Fast:** `qwen4-35b-a3b` plans every turn it can. It has two tools: `plan_steps` (the
     ADR-0017 schema: steps on named controls, grounded from a DOM readback by label, the
     model's point only as fallback, each checked by readback) and `done` (a proposal, never a
     finish). It sees the newest 2 frames.
   - **Strong:** the Claude `StepPlanner` with every tool, including `finish`.
2. **Claude takes over on doubt.** The reason is logged per turn (`ANYDIVE_PLAN_LOG`):
   - `chain:<reason>`: a step could not be grounded (`not_found`, `ambiguous`, `offscreen`),
     its hit target did not carry the label (`hit_mismatch`), the action failed, or its
     `expect` did not hold. On `expect_failed` with a changed screen, the fast model first gets
     one more turn with the report (often a wrong guess at a message's wording).
   - `refused` / `invalid`: no tool call, or an invalid one. A call written as text
     (`plan_steps({...})`, `done: ...`) is recovered first, and a label put in `near` with no
     target is used as the target.
   - `no_change`: the fast turn left the screen as it was.
   - `stalled`: 2 fast turns in a row reached no screen not seen before (N = 2; at 3, stalls
     ran into the time budget in the smoke run).
   - `repair` / `confirm_done`: see completion below.
   - `irreversible` (added after 0.1.0): a planned step clicks a control that deletes or
     discards (Delete, Remove, Trash, Discard, Clear, ...). The plan does not run, and Claude keeps
     control to the end of the run. See [G-2](../gates/g2.md), the `todo-clear-finished` failure.
3. **Handover.** Claude starts afresh from the newest frame, with the evidence (the chain report
   or the refusal) and the last 20 steps taken. After a *clean* Claude turn (every call
   succeeded, no chain stopped, no finish) control returns to the fast model, at most 3
   handovers per run (`MAX_HANDOVERS`; without it, `catalog-wishlist-two` ping-ponged to the
   time budget). `ANYDIVE_FAST_RETURN=0` keeps Claude in control instead.
4. **Completion: the fast model cannot finish.** Its `done` is verified like any done
   (ADR-0019): the task's assertions through the oracle when there are any, else derived
   criteria and one Claude confirm. Passed: the next turn is a `finish` with no model call.
   Not passed: Claude repairs and keeps control to the end of the run.
5. **Trace (C-7).** A fast turn's `model_call` has role `easy`; a Claude turn has role
   `planner` (`repair` after a failed done, once RFC 0007 lands). Handover reasons are in the
   plan log, not the trace: C-7 `events` are takeover, resume, stop and error only.
6. **Settle.** The loop's settle after a turn ends when no frame at all comes for `settle_s`:
   the executor sends frames only on change, so no frame means the action changed nothing
   visible, and waiting out `3 * settle_s` (ADR-0017) cost about 0.8 s per such turn. A frame
   captured before the change still keeps the wait going, as before.
7. **Config (C-9, additive).** `[loop] fast_planner = "openrouter:qwen/qwen4-35b-a3b"`. Off when
   unset or without that provider's key; it needs a Claude planner and is also the executor
   model when `executor_model` is unset. `[models] planner` stays Claude. **Off by default.**

## Measurements
Browser suite, 22 tasks, Claude Sonnet 5.5, Jev judge, same executor build. The fast-planner
arm ran `--repeat 3`; Claude-only and named-steps were re-run at `--repeat 1` on the same
build, because this build changed them too (verify-and-repair, settle).

| Arm | Success | Median burst_gap | Claude calls/task | Wall s/task | USD/run |
| --- | --- | --- | --- | --- | --- |
| Claude only (ADR-0017, repeat 2) | 42/44 (95%) | 2649 ms | 4.32 | 11.8 | 0.0345 |
| Named steps (ADR-0017, repeat 2) | 44/44 (100%) | 2555 ms | 3.64 | 9.5 | 0.0265 |
| Claude only, this build | 21/22 (95%) | 2507 ms | 4.86 | 12.6 | 0.0410 |
| Named steps, this build | 22/22 (100%) | 2106 ms | 3.68 | 8.3 | 0.0296 |
| **Fast planner, this build** | **64/66 (97%)** | **1822 ms** | 1.70 | 9.4 | 0.0167 |
| Fast planner, before the settle change | 65/66 (98.5%) | 2147 ms | 1.12 | 9.1 | 0.0127 |

- **Who planned:** 224 fast turns and 112 Claude turns (67% / 33%), plus 41 finishes with no
  model call. Gaps before a fast burst: median 1338 ms (n 103; qwen TTFT 868 ms). Gaps before a
  Claude burst: median 2979 ms (n 60; Claude TTFT 1542 ms, often after a wasted fast turn).
- **Handover reasons** (66 runs): `no_change` 23, `invalid` 11, `chain:hit_mismatch` 6,
  `refused` 6, `chain:expect_failed` 4, `repair` 2, `chain:action_failed` 2, `chain:not_found`
  1, `chain:offscreen` 1, `stalled` 1. Control went back to the fast model 32 times.
- **Per task:** every task 3/3 except `catalog-wishlist-two` 1/3, which fails R-2 (more than
  2 in 10). It needs two items in a given order; the fast model adds them in the wrong order,
  and the page cannot reorder or remove, so Claude's repairs end in `impossible` or run out.
  Claude only also failed it (2/2 in ADR-0017, 1/1 here).
- **Return to the fast model after one clean Claude turn, or stay with Claude?** At
  `--repeat 1` (before the settle change and the last parse fixes): return 20/22, 2322 ms;
  stay 21/22, 2509 ms. Returning keeps more turns on the fast model (82 against 52), which is
  what lowers the gap; the success difference is one run either way. The default is return.

## Consequences
- **R-1 is met in this arm: 1822 ms against 2.0 s,** at 97% success and half the cost per run
  of Claude only. The settle change alone moved the arm from 2147 ms to 1822 ms.
- **R-2 is not fully met:** `catalog-wishlist-two` fails 2 of 3. It is a planning error (order
  of actions) that verification catches but cannot undo; Claude only fails it as well.
- `fast_planner` stays opt-in. Making it the default is the owner's call: it meets R-1 and
  costs less, with one task at risk under R-2.
- The fast model wastes about 1 s before most handovers (`no_change`, `invalid`, `refused`).
  Fewer of those, or a cheaper detection, is the next lever on the Claude gaps.
