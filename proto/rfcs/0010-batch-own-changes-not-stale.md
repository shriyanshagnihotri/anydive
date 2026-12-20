# RFC 0010: A batch's own changes do not make it stale; inspect is never stale

- Status: accepted
- Author: A-4 (owner request through A-0; macOS G-1 finding from A-3/A-10)
- Contracts: C-3 (`stale_frame` meaning), C-1 rule 3 unchanged
- Version: none. No schema field changes; the description of `stale_frame` in the contract prose
  (then in the internal handover) and ADR-0002 change. A-1 may still bump the patch for the meaning
  change.
- Kind: meaning change (breaking by the README's rule: it needs the owner's approval, which the
  request itself gives)

## Problem
`stale_frame` rejects a command whose 24 x 24 target region changed since `based_on_frame`. A
planner sends a batch of commands all planned on frame F. The batch's own earlier commands change
the screen: a colour click opens a properties panel, a key press switches a tool, a drag draws a
stroke. Later commands of the same batch then land in changed regions and are rejected, and rule 3
skips the rest of the batch.

- excalidraw-landscape-1 (browser): 10 `stale_frame` rejections, 72 commands skipped, out of 218.
  In batch ab0002, two colour clicks and `d` succeeded, then the first drag was rejected and 18
  commands were skipped. No frame had been sent between F and the batch start: every change came
  from the batch.
- textedit-hello-save (macOS G-1): the confirming `inspect` right after Cmd-S is rejected every
  run, because the save sheet and title change from that Cmd-S changed its region. The planner
  then stops. About 2-3 s lost per run.

The safety intent of `stale_frame` is to stop acting on a screen that changed for reasons the
planner did not foresee. Its own batch's effects are foreseen.

## Change
1. **Batch start mark.** When the first command of a batch starts (passes its checks and begins
   execution), the executor records the change state of every tile (the latest capture that
   changed it). A change captured after that mark is the batch's own.
2. **Region check within a batch.** A later command of the same batch is stale only if its target
   region changed after `based_on_frame` **and no later than the batch's start mark**. Changes
   between `based_on_frame` and the batch start (an app event, earlier input) still reject. The
   first command of a batch is checked as before.
3. **Takeover clears every mark.** After human input, the plain check applies again, so a change
   made by the person during a takeover makes the rest of the batch stale after resume.
4. **inspect is never stale.** It only reads, and reads the screen as it is now (accessibility,
   dom, text, still). Its region maps through `based_on_frame` when known, else the latest frame.
   `based_on_frame` stays required on an inspect with a region.
5. Unchanged: unknown frame and stalled capture still reject coordinate commands; `out_of_bounds`;
   the action-window check (RFC 0002/0003: another app came to the front) still rejects.

Trade-off, stated plainly: an unexpected app change that lands in the middle of a batch (a modal
that pops up on its own while the batch runs) cannot be told apart from the batch's own effects
by pixels, so it no longer halts the batch through `stale_frame`. It is still caught by takeover
(human input), by the action-window check (another app in front), and by the planner on its next
frame. The executor keeps at most 8 batch marks; an evicted batch falls back to the plain check,
which only rejects more.

## Who is affected
- A-2/A-4 executor core: `frames.Pipeline.Mark`/`ChangedBefore`, session `batchMarks`, inspect
  exemption (this PR).
- A-1: mock executor (same rules, new breaks `self_stale` and `stale_inspect`), conformance
  scenarios `code-stale-own-batch`, `code-stale-never-inspect`; `code-stale-region` now puts the
  stale command in a new batch.
- Brain (A-5/A-6): nothing required. Planners that split batches to dodge staleness can stop
  doing so. A planner must still look at the next frame to catch an unexpected mid-batch change.

## Migration
None on the wire. Executors without this change reject more, never less.

## Decision
Proposed by A-4 on 2026-12-20. Accepted: implemented and merged in #96 (meaning change only, no
schema change; released with `proto/VERSION` 0.1.5). Accepted by A-0.
