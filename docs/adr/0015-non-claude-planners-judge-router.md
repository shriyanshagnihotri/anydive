# ADR-0015: Non-Claude planners, the Jev judge and the rule router

- Status: accepted
- Date: 2026-12-20
- Agent: A-6
- Related: D-5, D-10, R-1, R-2, C-6, C-9, C-11, ADR-0008, ADR-0009, ADR-0012

## Context
R-1 (median `burst_gap_ms` at most 2.0 s) is at risk with Claude alone. A-0 measured faster first
tool calls on OpenRouter models: deepseek-v4.1-flash-1214 788 ms, qwen4-35b-a3b 939 ms and
Claude Sonnet 5.5 1617 ms. A-6 had to answer four questions. Can those models plan through C-2
without a native computer tool? Can TypeSafe Jev 1.16, on OpenRouter's Decisions API, judge or
ground cheaply? How should a router choose among the C-9 roles? Does a fast planner meet R-1
without hurting task success?

## Decision
1. **Generic planner.** `anydive.planner.generic.GenericPlanner` drives any chat model through
   plain function tools that share the computer-action names (`left_click`, `type`, `key`, ...)
   plus `inspect`, `launch` and `finish`. It subclasses `ClaudePlanner`, so announce-early (RFC
   0001), ready and halt semantics are the same. `run_task` picks it for every non-`anthropic`
   planner ref. Every user turn ends with a batching nudge.
2. **Coordinates are per model, in the registry.** `coords` in `providers/models.toml` sets both
   what the prompt and tool schemas tell the model and how the brain converts the answer.
   Allowed values are `pixels` and `norm1000`; out-of-frame points become tool errors.

   Measured on 24 named controls of the six fixture pages, one click each, hits inside the DOM
   bounds:

   | Model | Told 0-1000 | Told pixels |
   | --- | --- | --- |
   | qwen4-35b-a3b | 24/24 | 0/24 |
   | deepseek-v4.1-flash-1214 | 21/24 | 6/24 |

   deepseek mixes conventions from call to call (y at 1.25x, x at 0.78x of the target).
   Both models are registered as `norm1000`.
3. **Jev judge, only for screen checks the readback cannot settle.** `JudgedOracle` wraps
   `ReadbackOracle`. When a `text_visible` or `element_state` check comes back `unknown`, it asks
   the judge. The evidence is the newest frame and a `text` readback, never the planner's account
   (D-10). Jev answers `noul`: at or above 0.85 is `pass`, at or below 0.15 is `fail`, anything
   between stays `unknown`. The check row's `evidence_ref` starts with `judge:`.

   `run_task` turns this on when the `judge` role names a Decisions model, e.g.
   `openrouter:typesafe/jev-1.16`. A chat-model judge (`ChatJudge`, e.g. the Claude fallback) is
   used only when passed in, so default runs keep their cost.

   `url_is` is opt-in, because headless frames show no address bar. On four live `url_is` checks
   Jev gave one confident false `fail` (on a page showing the confirmed order) and left three
   `unknown`.
4. **No Jev grounding.** Jev `box` hit 17/24 of the same targets. Its boxes sit about one form row
   too high. It took a median 0.41 s per call at about $0.00006. Both fast planners click better on
   their own once told the right convention, so a grounding tool or post-step would cost about
   0.4 s per click and lower accuracy. Nothing is shipped; `DecisionsClient` keeps `box` for
   later use.
5. **Rule router.** `anydive.router.RuleRouter` replaces `ConfiguredRouter` in `run_task`. Rules,
   in order:
   - After a failed or rejected result, or `hints["retries"] > 0`, use the planner model.
   - When `hints["kind"] == "easy"` or the budget left is low, use the `easy` model, but only if
     it has image and tool calls and is served by the planner's provider. The loop swaps the
     model id, not the provider.
   - Other roles get their configured model if it has the role's capabilities, else the planner,
     else the C-9 Claude fallback.

   A model the registry does not list is chosen only when it is the configured planner itself.
   With only an Anthropic key, every role resolves to Claude.

## Measurements
Browser suite: 22 tasks, headless Chromium, the A-6 branches, 2026-12-20. Jev was the configured
judge in every arm.

| Model | Runs | task_success | Without the 2 `url_is` tasks | burst_gap_ms (median) | first_action_ms (median) | Cost per run (mean) | R-1 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| anthropic:claude-sonnet-5-5 | 44 (2 x 22) | 89% (39/44) | 97.5% (39/40) | 3121 | 1928 | $0.033 | STOP |
| openrouter:qwen/qwen4-35b-a3b | 66 (3 x 22) | 79% (52/66) | 87% (52/60) | 1417 | 1100 | $0.0013 | PASS |
| openrouter:deepseek/deepseek-v4.1-flash-1214 | 66 (3 x 22) | 58% (38/66) | 63% (38/60) | 1174 | 853 | $0.079 | PASS |

- `form-order-pro` and `table-find-last-item` assert `url_is`, which stays `unknown` (ADR-0012),
  so no model can pass them.
- The judge never fired. No `text_visible` or `element_state` check was `unknown`; the only
  unknowns were `url_is`.
- qwen's remaining failures: it finished without checking a save that had expired
  (`settings-session-expired`, 0/3), plus 1-2 of 3 on three catalog tasks.
- deepseek missed clicks (see 2 above) and spent many one-action turns: 47 model calls per run
  against 8 for qwen. That made it the most expensive arm despite low token prices.

## Consequences
- A fast planner meets R-1: qwen4 at 1.42 s and deepseek at 1.17 s, against Claude at 3.1 s.
  It does not yet keep task success. Without the `url_is` tasks, qwen is 10 points below Claude
  and misses R-2's per-task bar on three tasks. Jev does not change this: it is not on the action
  path, and it resolved none of the unknowns that decided a run.
- Choosing a planner is a config change. A model added to the registry needs a measured `coords`
  value. Doctor (`python -m anydive.providers.check`) lists the registry and the keys.
- Deciding `url_is` needs the URL readback gap of ADR-0012 closed in C-2, not a judge.
