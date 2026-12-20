# Held-out tasks: do not read

**Agents other than A-9 must not open, read, grep or quote `heldout/tasks.yaml`.**

These five tasks measure whether AnyDive generalises. A benchmark the loop was tuned on stops
measuring anything (A-9 brief, "Watch for"). If you build the loop, planner, providers, router,
safety or verification, tune against `tasks/` only. The runner loads this file only for
`--suite heldout`, and reports from it are shared as totals, not per-task traces.

They use the same fixture pages and the same task format as `tasks/`.
