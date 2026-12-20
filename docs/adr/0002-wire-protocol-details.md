# ADR-0002: Wire protocol details where C-1 to C-3 are silent

- Status: accepted
- Date: 2026-12-20
- Agent: A-1
- Related: C-1, C-2, C-3, C-7, D-6, D-7, D-8, RFC 0001

## Context
Contracts C-1 to C-3 list message types, fields and rules in prose. Eleven agents build against
them, so every gap must be closed once, in `proto/schemas/`, with an example in `proto/examples/`.
This ADR lists each gap and the decision. The schemas are authoritative; this explains them.

## Decision

**Session lifecycle**
- On connect the executor sends `hello` first. It picks the session id; the brain echoes it in
  every envelope. `seq` starts at 1 and increases by one per sender. `ts_us` is per sender.
- `hello` body: `protocol_versions` (`"major.minor"` strings, e.g. `["0.1"]`), `executor_version`,
  `target`, `displays` (id, native width/height, `scale` = pixels per point, `primary`),
  `capabilities` (`inspect_kinds`, `image_formats`, `overlay`, `human_input`), `commands`
  (supported command types), `limits` (`freshness_ms`, `max_wait_ms`, `text_chunk_chars`,
  `default_deadline_ms`).
- `ready` body: `version` (one of hello's), `capture` (`max_fps`, `max_width`, `format`,
  optional `display`), `hard_rules` (`exclude_from_capture` {apps, windows}, `allow` {apps,
  domains}, shaped like C-8), optional `interactive` (default true).
- Anything but `ready` or `stop` before `ready` gets `error` `not_ready` and is dropped (no
  result). An unspoken version gets `error` `version_unsupported` and the executor closes.
- A second connection gets `error` `session_busy` (session `""`) and is closed.
- Disconnect ends the session. A reconnect is a new session with a new `hello`; nothing resumes.
- `stop` message: `reason` (`done`, `aborted`, `shutdown`, `error`, `ack`) and optional `detail`.
  The executor releases all input, answers a brain `stop` with `stop` `ack`, and closes. Queued
  commands get no result once a session is stopping.
- The `stop` *command* (C-2) is different: args `outcome` (`done`, `impossible`) and `reason`.
  The executor records it and returns `succeeded`; it never ends the session.

**Protocol errors.** The `error` message carries a `ProtocolErrorCode`, separate from C-3:
`bad_message`, `unknown_type`, `version_unsupported`, `session_busy`, `not_ready`, `bad_seq`,
`bad_revision`, `unauthorized`, `internal`. A command that fails its schema gets `bad_message`
and no result; its id is not registered. A well-formed command of a type the target lacks gets a
result `rejected`/`unsupported`.

**Frames.** `frame_id` is an opaque id. `width`/`height` are frame pixels after downscaling.
`hash` is hex and differs from the previous frame's. `changed_region` is one bounding box in
frame pixels of everything that changed since the previous frame; it is absent on the first frame
after `ready` (everything changed). Frames are never closer than `1/max_fps` apart.

**Instructions and revisions.** `instruction` carries `revision` and `source` only; the text stays
in the brain (D-6). The current revision starts at 0. An `instruction` or `resume` whose revision
is not above the current one gets `error` `bad_revision` and changes nothing. A command whose
revision is above the current one raises the current revision, as if an instruction arrived.

**Announced, ready and withdrawn on the wire.** The same `command` message is sent again with the
same `id`: first `state: announced` (args optional, the place in the queue is reserved), then
`state: ready` with full args, or `state: withdrawn` to drop it (RFC 0001). `ready` without a
prior `announced` is fine. A withdrawn command gets `rejected`/`withdrawn`, which halts its batch.
A message for an id that is already ready, running or finished, or a second `announced`, gets an
immediate `rejected`/`duplicate_id` result that is outside the queue order and does not halt the
batch; the original command is unaffected.

**Queue, batches and deadlines.** Commands run strictly in the order their ids were first seen,
across batches (D-8). An announced command at the head blocks the queue until it is readied,
withdrawn, times out or its batch halts. `deadline_ms` (default `limits.default_deadline_ms`,
30000) is counted from when the id was first seen, so it covers announce wait, queue wait and
execution. A command whose deadline lapsed before it starts gets `failed`/`timeout` without
running; a running command is cancelled at its deadline with `failed`/`timeout`. Timeout halts the
batch like any failure. Batch halting applies to every later command of the batch, including ones
that arrive after the halt and announced ones, which are skipped without waiting for `ready`.

**Checks at the start of execution, in this order.** 0 paused by takeover (`takeover`; rule 4
wins over batch halting); 1 batch halted (`skipped`/`batch_halted`); 2 withdrawn (`withdrawn`);
3 deadline (`timeout`); 3a still announced: wait; 4 revision older than current (`superseded`);
5 type or inspect kind not
supported (`unsupported`); 6 hard rules (`not_allowed`: launch outside `allow` or of an excluded
app); 7 unknown `based_on_frame` or capture stalled (`stale_frame`); 8 coordinates outside the
referenced frame (`out_of_bounds`); 9 target region changed (`stale_frame`).

**Freshness (`stale_frame`).** The target region of a command is a 24 x 24 frame-pixel box
centred on each point it uses (click, move, scroll: x/y; drag: from and to; inspect: its region).
Stale when: the region intersects any change captured after `based_on_frame` (sent or not yet
sent); or `based_on_frame` is unknown to the executor (it keeps at least the last 64 frames); or
the executor's latest capture is older than `freshness_ms` (it cannot vouch for the screen).
A frame that is merely old but whose region is unchanged is fresh, so a blinking cursor elsewhere
rejects nothing. RFC 0010: within a batch, only changes captured before the batch's first command
started count (its own changes never make it stale; takeover resets this), and `inspect` is never
stale. `based_on_frame` is required on ready `move`, `click`, `drag`, `scroll`, and on
`inspect` with a region; elsewhere it is optional and only checked for being known.

**Takeover and resume.** On human input or the stop key the executor pauses, releases all input,
then sends `takeover`. A command running at that moment ends `failed`/`takeover`; every queued
command, and every command arriving while paused, is `rejected`/`takeover` (rule 4 wins over batch
halting). `resume` must carry a revision above the current one; it becomes the current revision.
Likewise a `text` command interrupted between chunks by a new revision ends `failed`/`superseded`.
These are the only codes valid with two statuses; `result.schema.json` enforces every pairing.

**Results.** `held_modifiers` lists every key held by the executor after the command (any key
from `hold`, not only modifiers); it is empty after stop, disconnect or takeover. Timing fields are
present only once execution started. `inspect` sends its `readback` (`id`, `kind`, `payload`,
`truncated`) before its result. Payload by kind: `accessibility`/`dom` -> `{nodes: [UINode]}`,
`text` -> `{text}`, `still` -> `{region, image}`.

**Inspect.** Args: `kind`, optional `region` (frame pixels), `query` {role, name, selector, text}
(all given fields must match; name and text are case-insensitive substrings), `max_nodes` (default
200, max 2000).

**Approvals.** `approval.request` (`command_id`, `summary`, `timeout_s`, optional `class`). The
command itself is sent `ready` only after an allow. Exactly one `approval.reply` (`decision`,
`by`: `overlay`, `timeout`, or `unavailable` when the target has no overlay, which is an immediate
deny).

**Overlay.** `label`, `strokes` (points in frame pixels, `kind` trail/ink/highlight), `clear`,
optional `frame_id`. No reply.

**Trace (C-7).** One `TraceEvent` per table row: `{run_id, kind, row}` with kind one of `run`,
`instruction`, `frame`, `model_call`, `command`, `result`, `approval`, `check`, `event`. Optional
columns are omitted, never null.

## Consequences
A-2 implements exactly these checks; the conformance kit (A-1.5) tests each one. A-5 sends
`announced` when a tool call starts streaming and `withdrawn` when the gate denies it. Changing any
of this needs an RFC (D-14).
