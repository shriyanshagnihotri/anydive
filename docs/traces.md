# Traces

Every run records a complete trace: the instruction and its revisions, frame references, every model
call with timing and token counts, every command and result, approvals, and verification checks
(contract C-7, schema in [`proto/schemas/c7/`](../proto/schemas/c7)).

## Where traces live

- One directory per run: `$ANYDIVE_HOME/runs/<run_id>/` (see [Configuration](configuration.md)),
  holding `trace.db`, a SQLite database with one table per C-7 table.
- Writing never waits on the disk: rows go on a queue that a background thread commits in batches.
- Programs that pass `trace_path` to `run_task` (the bench does) get JSON lines instead.
- Frames are not stored unless the run opts into recording with `ANYDIVE_RECORD=1` (D-11). Then
  each frame the executor sends goes to `frames/` in the run directory, up to 256 MiB per run.
  Only frames the executor sent are kept, so windows excluded from capture never appear. Audio is
  never recorded.

## Reading and exporting

`anydive.trace` reads both forms: `show_run` summarises a run, `export_jsonl` writes it as JSON
lines of C-7 events. Export is redacted by default: typed text is kept as its length only; the instruction
text, and screen text a check looks for, are kept as their length and a short hash; URLs
lose their query strings, and anything that looks like a key, token or password is replaced by
`[redacted]`.

A one-page HTML report of a run (`export_html`) shows its timeline, every step with the model
role that took it, the commands and their results, checks, approvals, model calls and cost.

<!-- TODO(A-11): add the `anydive trace show` / `trace export` commands once A-10 ships them. -->
