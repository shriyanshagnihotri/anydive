# Traces

> **Pending.** The trace store and evidence export have not merged yet.

<!-- TODO(A-11): fill from A-8 (brain/anydive/trace/, brain/anydive/verify/) and the trace commands
from A-10 once merged. -->

Every run will record a complete trace: the instruction and its revisions, frame references, every model
call with timing and token counts, every command and result, approvals, and verification checks
(contract C-7, schema in [`proto/schemas/c7/`](../proto/schemas/c7)).

Planned behaviour:

- One directory per run under `$ANYDIVE_HOME/runs/<run_id>/` (see [Configuration](configuration.md)).
- Frames are not stored unless the run opts into recording with `ANYDIVE_RECORD=1` (D-11).
- Text typed into a field marked secure is stored as a length only.
- Export as JSON lines, with redaction on by default.

The commands to read and export traces will be listed here once the command-line tool ships.
