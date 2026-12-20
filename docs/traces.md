# Traces

Every run records a complete trace: the instruction and its revisions, frame references, every model
call with timing and token counts, every command and result, approvals, and verification checks
(contract C-7, schema in [`proto/schemas/c7/`](../proto/schemas/c7)).

## Where traces live

- One directory per run: `$ANYDIVE_HOME/runs/<run_id>/` (see [Configuration](configuration.md)),
  holding `trace.db`, a SQLite database with one table per C-7 table.
- Writing never waits on the disk: rows go on a queue that a background thread commits in batches.
- Programs that pass `trace_path` to `run_task` (the bench does) get JSON lines instead.
- Frames are not stored unless the run opts into recording with `anydive run --record` or
  `ANYDIVE_RECORD=1` (D-11). Then
  each frame the executor sends goes to `frames/` in the run directory, up to 256 MiB per run.
  With `trace_path`, `frames/` sits beside the JSON-lines file (bench runs: `ANYDIVE_RECORD=1`).
  Only frames the executor sent are kept, so windows excluded from capture never appear. Audio is
  never recorded.

## Reading and exporting

From the command line, where `RUN` is a run id, a unique prefix of one, `last`, a run directory or a
trace file:

```sh
anydive trace list                            # newest first
anydive trace show last                       # outcome, commands, approvals, checks, model calls, cost
anydive trace export last > run.jsonl         # C-7 events as JSON lines
anydive trace export last --html -o run.html  # one self-contained HTML page
```

`show` and `export` are redacted unless you pass `--no-redact`: typed text is kept as its length
only; the instruction text, the text or value a check looks for, the planner's reason in a `stop`
command, and the note of a verify-and-repair event (both often repeat what was typed) are kept as their
length and a short hash; URLs lose their query strings; and anything that looks like a key, token or
password is replaced by `[redacted]`.

The stored trace itself keeps the text of a `text` command when the field is known not to be secure:
steps of the fast planner type into a field they have read back first, so the store has their text
(C-7). Text typed into a secure field, or wherever focus is not known (Claude's own typing), is stored
as its length only. Exports apply the rules above to all of it.

The HTML report shows the run's timeline, every step with the model role that took it, the commands
and their results, checks, approvals, model calls and cost. Through MCP, the `get_trace` tool returns
the same redacted events.

From Python, `anydive.trace` has the same operations: `list_runs`, `show_run`, `export_jsonl`,
`export_html` and `load_trace` (typed, unredacted rows for your own analysis). The bench computes its
C-11 metrics from the same traces (see [Bench](bench.md)).
