# ADR-0019: Verify and repair at done, and checks for tasks without assertions

- Status: accepted
- Date: 2026-12-20
- Agent: A-6
- Related: R-2, C-7, C-9, C-10, ADR-0012, ADR-0018, RFC 0007

## Context
A planner's `finish(done)` used to end the run. The oracle then checked the task's assertions
once at the end, so a wrong end state was only reported, never fixed. With a fast planner in
front (ADR-0018), a mistaken `done` is more likely. Real tasks usually come with no assertions,
and then nothing was checked at all.

## Decision
1. **Verify before finishing.** When the planner declares done (Claude's `finish`, or the fast
   planner's `done` proposal), the loop runs the checks first:
   - Supplied assertions: through the oracle (readback, then the Jev judge for `unknown`
     screen checks). All must pass.
   - Otherwise, derived criteria (below). One that does not pass is a guess, not proof: it
     goes, with its evidence, to **one Claude confirm** call (the instruction, the newest frame
     and the failing checks; answers `done` true or false with a reason).
   - Nothing to check and no confirm: the done stands, as before.
2. **Repair.** If the checks fail or stay unknown, the run does not finish. Claude (never the
   fast model) gets the failing checks with their evidence; the newest frame and readbacks are
   in its observation as usual. It makes repair turns until it declares done again, then the
   checks run again. With the fast planner, Claude keeps control to the end of the run.
3. **Cap.** `[loop] max_repairs` (default 2) repair episodes, within the step, time and cost
   budgets. When they run out: FAILURE, reason `verification failed after N repairs`.
   `max_repairs = 0` turns verification at done off: the end check decides, as before.
4. **Derived criteria for real tasks.** With no assertions given, Claude derives 1-3 checkable
   success criteria from the instruction (`text_visible`, `element_state`, `url_is`,
   `file_exists`; invalid ones are dropped). The call starts with the run, in parallel with the
   first planner turn, so it adds nothing to the time to first action. `[loop] derive_checks`
   (default true) turns it off. The calls go to the Claude provider `run_task` builds; a caller
   that injects its own `provider` gets none unless it passes `check_provider`.
5. **Trace (C-7).** Derived criteria are ordinary `check` rows whose `check_id` ends in `d`;
   supplied ones end in a digit. `RunOutcome.derived` lists the criteria and
   `RunOutcome.repairs` counts repairs. Each failed verification is an `error` event with
   source `verify` and the evidence. The derive and confirm calls are `model_call` rows with
   role `judge` (call ids `-dN`, `-cN`), billed to the run. A repair turn is role `repair`
   once RFC 0007 adds it to `ModelRole`; until then it is `planner`.
6. **Mid-task checks are unchanged:** the chain still checks each step by readback (ADR-0017).
7. **Bench arm without supplied assertions:** `ANYDIVE_HIDE_ASSERTIONS=1` keeps the bench's
   assertions from the loop; they are checked only at the end, for scoring.
8. **Secure fields in the trace (C-7).** The loop now writes `{"text_length": n}` for typed
   text unless the field is known not to be secure. Only the chain knows that: its DOM-grounded
   field carries the `secure` state of password inputs. Claude's own typing goes to whatever
   has focus, which the loop cannot see, so it is stored as a length. A secure field is also no
   longer checked by value after typing, since its value is never read back.

## Measurements
Browser suite, 22 tasks, fast planner (ADR-0018), same build unless noted.

- **Repairs with supplied assertions** (fast planner, `--repeat 3`, 66 runs): 5 runs needed
  repairs and 3 of them were rescued (`overlay-dismiss-download`, `settings-enable-
  notifications`, `catalog-find-product`, each after one repair of about 4 s and 0.013-0.022
  USD). The other 2 were `catalog-wishlist-two` (items added in the wrong order; the page
  cannot undo it), which ended `impossible` and `verification failed after 2 repairs`. Repair
  turns cost 0.247 USD in total, mean 14.8 s per repaired run. On the previous build, also
  `--repeat 3`: 4 runs repaired, 3 rescued, 0.144 USD.
- **Claude only** (`--repeat 1`): 1 run repaired (`catalog-wishlist-two`), not rescued.
- **No supplied assertions** (fast planner, assertions hidden from the loop, scored by the
  bench): 22/22 success, median burst_gap 2095 ms, 0.0194 USD/run.
  - 22 derive calls (0.0355 USD, median 1160 ms, in parallel with the first turn), 32 derived
    checks: 24 `text_visible`, 8 `element_state`; 23 passed, 9 failed.
  - 6 Claude confirms (0.0394 USD, median 2270 ms); all confirmed done, so no repairs.
  - On the previous build: 21/22; 3 runs repaired and 2 rescued; the failure
    (`todo-clear-finished`) had deleted the wrong items, which the confirm caught.

## Consequences
- A wrong `done` no longer counts as a success, and most of them are fixed: 3 of 5 repaired
  runs were rescued with supplied assertions, 2 of 3 without. A repair costs about 4 s and 2
  cents when it works.
- Repairs cannot undo irreversible mistakes (`catalog-wishlist-two`); they turn a false success
  into an honest failure.
- Derived `text_visible` criteria are often wrong guesses (9 of 32 failed on runs that had
  succeeded), so derived checks rely on the Claude confirm; it cost 6 calls in 22 runs.
- The per-run cost of verification without assertions is about 0.0034 USD.
