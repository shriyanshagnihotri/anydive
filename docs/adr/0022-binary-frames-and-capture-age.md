# ADR-0022: Binary frames and capture age on C-5

- Status: accepted
- Date: 2026-12-22
- Agent: A-3
- Related: C-1, C-5, D-11, ADR-0002, ADR-0006, ADR-0007, RFC 0002

## Context
Every macOS frame crossed the helper's pipe as PNG in base64 in a JSON line. The helper encoded it,
the executor decoded it, and the core then scaled the pixels down and encoded them again for the
brain. ADR-0006 called this the version 0 path. PNG cost depends on the picture, and a photo
wallpaper is close to its worst case.

The executor also stamped a frame with the time it finished decoding, not the time of capture. A
frame from before a click could therefore carry a time after it, and pass the check that the brain
has seen the screen as it was after the action (`WaitShown`).

## Decision
1. **Message bodies.** Any C-5 line may carry a top-level `body: N`. Exactly N raw bytes follow its
   newline, then the next line. Nothing is written in between. A negative N, or one above 256 MiB,
   means the stream is out of step: the executor stops the helper, and the usual restart follows.
2. **`format: "binary"`** for `capture.start`. The `frame` notification has no `data`; its body is
   the `raw` pixels (top-down BGRA, no padding). The executor swaps the channels in place, so a
   frame is copied once out of the pipe and never encoded or decoded.
3. **Negotiation.** `describe` gains `frame_formats`. The executor asks for `binary` only when it is
   listed, else for `png`, and asks again when a helper restarts. An older helper works with a newer executor and the other way round, so
   `protocol` stays `c5/1`. `png` and `raw` are unchanged.
4. **`age_ns`** in `frame`: time from when ScreenCaptureKit delivered the frame until the helper hands
   it to the pipe. The
   processes share no clock, so they exchange an age. `CapturedAt` is the arrival of the line minus
   the age. Capture times never go back: a frame overtaken by an idle repeat takes the repeat's time.
   Without `age_ns` (older helper) it is the arrival, which is still before the decode.
   An idle repeat (ADR-0007) claims the screen still looks the same, so none is sent while a newer
   frame is part way through the pipe.
5. **Idle repeats are hashed once.** The target repeats its last image while the screen is idle
   (ADR-0007). The core now recognises the same image and reuses its tile means. A target must not
   change an image it has delivered; none did.

Frames still exist only in memory (D-11), and exclusions still apply at capture time.

## Measurements
2026-12-22, a scripted helper with the shipped packing and PNG code, the real macOS target, a real
pipe. The picture is synthetic: a repository image as wallpaper with a repository screenshot on
top, 4096x2304. Two rounds of 20 frames per format, alternating:

| | PNG in JSON | Binary |
| --- | --- | --- |
| Capture to decoded image, median | 509 / 462 ms | 63 / 33 ms |
| Executor CPU per frame | 217 / 219 ms | 31 / 21 ms |
| Time the pipe is busy, mean | 13 ms | 40 ms |

A flat picture compresses well and gains less: about 90 ms of encoding and decoding on a mostly
empty 4096x2304 frame.

With real ScreenCaptureKit frames of a working 4096x2304 desktop, kept in memory only, the median
from capture to decoded image fell from 146 ms (p90 183) to 78 ms (p90 134).

On whole tasks the gain does not show. Live `r1-macos` runs the same day passed as often as before,
but the gap between bursts did not measurably change, because one model call takes most of it. The
runs and their limits are in [the G-1 notes](../gates/g1.md).

## Alternatives
- **`raw` as it was.** Slower than PNG: base64 and JSON for 38 MB cost more than the encoding.
- **Shared memory.** Saves the pipe copy too, but needs lifetime and cleanup rules across a helper
  crash. The pipe is now a small part of the frame's cost.
- **Scaling in the helper.** Smaller frames, but freshness is judged on native pixels (ADR-0002).

Two ideas for faster model calls were measured in the same study and rejected. Both rest on the
guess that uploading earlier screenshots slows a turn. Real planner, `claude-sonnet-5-5`, thinking
off, synthetic 258 KB frames, conversations of ten turns:

- **Message threads** (the API keeps the conversation, so a turn sends only new messages). The
  tenth request shrank from 3.5 MB to 0.36 MB. The median first token did not improve: 2659 ms
  against 2565 ms, faster in 11 of 27 paired turns. It would also have Anthropic keep the screenshots
  for up to an hour, which today's requests do not ask for.
- **Lossless WebP frames.** About 21% smaller requests, no faster first token (2772 ms against
  2557 ms, three conversations each, on a machine that was also building).

## Consequences
The pipe is busy for longer per frame, so an answer from the helper can wait up to about 40 ms
behind a 4K frame instead of 13 ms. On human input the helper still releases input before it
reports, so only the report can wait. The helper's main thread serves the event tap that every key and
click passes through, so replies to requests handled there (`overlay.update`) and approval answers
are written from another queue and never make it wait for the pipe.

True capture times make the brain's settle step stricter. A frame captured before the action
finished no longer passes for one captured after it, so a turn whose visible change came early may
wait up to `settle_s` (0.4 s) where the late stamp used to hide that. In the live runs the median wait
between the last action and the next model call was 27 ms on a quiet machine, against 78 ms before,
and 141 ms on a busy one. Changing C-5 still means changing both halves and ADR-0006 in one pull request.
