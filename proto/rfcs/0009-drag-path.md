# RFC 0009: Drag along a path

- Status: accepted
- Author: A-4 (owner request through A-0)
- Contracts: C-2 (`DragArgs`), C-5 (the shim decodes the same args)
- Version: 0.1.4 -> 0.1.5 (this PR bumps it; A-1 may renumber if RFC 0007/0008 land first)
- Kind: additive

## Problem
A canvas drawing run on excalidraw.com could only draw straight strokes: `drag` goes from `from`
to `to` in a straight line. Birds, waves, ripples and hills need curves, and a planner that fakes
them with many short drags gets a separate shape per segment. The owner also saw drags that
canvas apps ignored: a canvas draws from the pointermove events between pointerdown and
pointerup, so a drag must send several moves with the button held, never a jump.

## Change
`DragArgs` gets three optional fields:

| Field | Type | Meaning |
| --- | --- | --- |
| `path` | 1..500 `Point` | Waypoints visited in order between `from` and `to` with the button held: `from`, `path[0]`, ..., `to`. Absent: a straight drag. |
| `steps` | 2..2000 | Pointer moves sent between press and release, at even times and spaced by distance along the whole path. Every waypoint is also visited. Default `max(8, duration_ms / 16)`. |
| `easing` | `linear` \| `ease_in_out` | How progress along the path follows time. Default `linear`. |

`duration_ms` (unchanged range 0..5000, default 300) now covers the whole path, spread by
distance. Every drag, with or without `path`, sends at least 8 moves with the button held, even
with `duration_ms: 0`; the move at `duration_ms` is at `to`. Then three settle moves, 16 ms apart,
land half a point and a quarter point past `to` along the last direction and finally on `to`, then
the release. Apps that smooth strokes drop or trail the newest point; without the settle moves a
stroke on excalidraw.com ended visibly short of `to`. The browser target also waits two rendered
frames (at most 150 ms) before and after the release, so a stroke is finished before the next
press.

Executor rules:
- Every path point is in frame pixels, mapped like `from` and `to`, and checked for
  `out_of_bounds`.
- The freshness target region of a drag stays its press and release points (`from`, `to`). The
  path is where the stroke goes, usually over content the batch itself is drawing.
- The plan is the same on every target (`executor/targets/drag.go`, mirrored by
  `shims/macos/Sources/ShimKit/InputLogic.swift` `dragPlan`): browser sends DevTools
  `mouseMoved` with `buttons` set, macOS posts `…MouseDragged` CGEvents.

## Who is affected
- A-4: browser target, session mapping and validation, fake target unchanged (records args).
- A-3: macOS shim `drag` follows the plan (done in this PR; please review).
- A-1: schema, examples `42-command-drag-path.json`, invalid `drag-steps-1.json`, mock executor
  bounds for path points, conformance scenario `c2-drag-path` (break `drag_path_unchecked`).
- A-5/A-6 planners: new custom tool `draw_path` (`points: [[x, y], ...]`, `duration_ms`, `easing`)
  for the Claude and generic planners; it maps to one `drag` with `path`. The computer toolset's
  `left_click_drag` stays a straight drag.

## Migration
None. Readers that ignore unknown fields drag straight from `from` to `to`.

## Decision
Proposed by A-4 on 2026-12-20. Accepted: implemented and merged in #96 with `proto/VERSION` 0.1.5
(additive). Accepted by A-0.
