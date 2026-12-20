# ADR-0016: Faster Claude turns and opt-in easy-step routing

- Status: accepted
- Date: 2026-12-20
- Agent: A-6
- Related: R-1, R-2, C-6, C-7, C-9, C-11, ADR-0015

## Context
Claude stays the default planner. On the browser suite it had a median `burst_gap_ms` of about
3.1 s, against R-1's 2.0 s. A-0 asked A-6 to narrow the gap without losing R-2, using two levers:
- cut Claude's think time;
- route easy steps to `qwen4-35b-a3b`.

Where the time went, from 44 Claude runs (231 model calls, C-7 traces):
- **Time to the first token: 1.8 s median.** This is the floor for one Claude turn.
  - Prompt caching already worked: 11.2k of 12.9k input tokens were cached per call.
  - Frame size did not matter: 1280 px and 1024 px frames were within 0.1 s.
  - `between_tools` thinking did not matter either: no thinking blocks appeared at effort `low`.
- **Turns that do not change the screen:**
  - 51 inspect-only verification turns;
  - `click + wait` was the most common turn, and gaps after a burst that held a wait ran 1 s
    longer;
  - the loop's full 0.4 s settle after every turn, although the next frame usually arrived
    within 70 ms.
- **`stale_frame` was not a loop on the browser target:** each of the 17 was followed directly by
  the corrected click. The TextEdit loop seen on the Mac could not be re-measured; work stayed on
  the browser target.

## Decision
1. **Settle only when needed.** After a turn, the loop waits for a newer frame only in two cases:
   - when no cached frame was captured after the last screen-changing command finished;
   - when any command did not succeed, so a takeover or stop event still has time to arrive.
2. **No verification-only turns when an oracle checks.** With assertions (`checked`), the Claude
   prompt says to finish as soon as the screenshot shows the task done, and to inspect only when
   it can't. The prompt also says not to end a turn with a screenshot or a wait.
3. **Trailing waits.** The Claude planner holds a `wait` until a call that runs on the executor
   follows it.
   - A wait that ends a turn which already changed the screen is sent with `ms: 0`.
   - A wait on its own runs in full.
4. **Easy-step routing, off by default** (`[loop] route_easy = true`):
   - When to route: the loop sends the router `hints["kind"] = "easy"` only right after a planner
     turn in which every command succeeded, at least one changed the screen, and the run did not
     finish. Nothing else may have happened in between: no takeover, reconnect or new
     instruction. Any failure, refusal or easy step sends the next step back to the planner.
   - The `easy` model may run on another provider (`RuleRouter(easy_any_provider=True)`). In
     that case `run_task` wraps the planner in a `RoutedPlanner`, and the easy step gets a
     `FastStepPlanner`:
     - a fresh conversation (task, progress, newest screenshot);
     - only `left_click`, `type` and `key`;
     - at most a named click followed by typing or a key;
     - no inspect, wait or finish.

     Claude gets its pending results back with a note of what the helper did.
   - The trace's `model_call` row has role `easy` and the routed model for every routed step.
5. **Judge calls in the trace** (PR #62): role `judge` rows, billed to the run.
6. A turn whose commands were all refused and withdrawn now counts as idle, so the run stops
   after three such turns. One routed run had looped for 3 minutes (US$0.28) on refused calls.

## Measurements
Browser suite: 22 tasks, `--repeat 2`, Claude Sonnet 5.5, Jev judge, 2026-12-20.

| Arm | task_success | Without the 2 `url_is` tasks | burst_gap_ms | first_action_ms | USD/run | Routed steps |
| --- | --- | --- | --- | --- | --- | --- |
| Baseline (main ec75570) | 86% (38/44) | 95% (38/40) | 3338 | 2127 | 0.034 | 0% |
| + lever 2 (1, 2; no trailing-wait change) | 91% (40/44) | 100% (40/40) | 2962 | 2184 | 0.032 | 0% |
| + trailing waits + routing (1-4) | 84% (37/44) | 92.5% (37/40) | 2311 | 1973 | 0.037 | 30% (108/356) |

- **Gaps in the routing arm:**
  - into a qwen burst: 1533 ms median;
  - into a Claude burst: 2621 ms, against 2962 ms in the lever 2 arm, when trailing waits still
    ran.
- **Routing failures:**
  - `catalog-wishlist-two`, 0/2: the fast step clicked a control Claude had not chosen;
  - `wizard-complete`, 1 of 2 aborted after Claude's calls kept being refused (see 6).

  In a debug run of `wizard-complete`, the fast step pressed the wizard's Next before the plan
  was chosen.
- The trailing-wait fix with a screenshot after the wait, and the idle guard, came after the
  last arm and are not measured. The spend cap (US$6) did not allow another arm.

## Consequences
- **Lever 2 is a clear win and is on.** It cuts the median gap by about 0.4-0.7 s and kept task
  success: 100% on the non-`url_is` tasks. Claude alone is still about 2.6 s per gap, because
  first token plus one settle is about 2.3 s. Claude cannot meet R-1 alone at today's latency.
- **Routing does not pass either bar, so it stays off.** It reaches 2.3 s, still above R-1, and
  costs R-2: 7.5 points, with two tasks at 0. Routing "the step after a good step" is not the
  same as routing an easy step. The fast model cannot tell which control Claude meant.
- A future attempt needs the strong planner to name the next step for the fast model, for example
  "click 'Add to wishlist' on Oak Serving Board". The fast model would then only ground and
  execute it, and the click would be checked against an accessibility readback. That needs the
  planner prompt and C-2 inspect, not just a router rule.
