# ADR-0021: Drawing phase: explore, compose, then draw in checked layers

- Status: accepted
- Date: 2026-12-21
- Agent: A-6
- Related: C-2, C-7, C-9, RFC 0009 (drag path), RFC 0010 (no self-inflicted stale_frame),
  ADR-0018, ADR-0019

## Context
Asked to "draw a detailed landscape with a house" on excalidraw.com, the step-by-step planner
drew a few unfilled outlines and emoji-like marks. The owner called it horrible next to a
reference that has snow-capped mountains, a house with roof, door and windows, pine trees, a sun
with rays, birds, a lake with ripples, hills with plants, everything filled, and a title. A
planner that decides one stroke at a time from screenshots has no plan for the whole picture.
It also guesses where controls are and loses colours it set earlier.

## Decision
When the instruction asks for a drawing (`wants_drawing`: draw, sketch, illustrate, paint,
doodle, diagram) and the planner is Claude, the loop runs a **drawing phase** before its first
turn. The phase is `anydive.draw.DrawRunner`, and it never contains app-specific code.

1. **Explore (generic).** Read the accessibility tree. One Claude call (`tool_plan`) maps the
   app's controls to five tool kinds: polyline (click points), freehand (one held stroke along a
   path, RFC 0009), rectangle, ellipse and text. Each kind gets activation steps (keys or a named
   control), a gesture and a finish. A second call (`style_plan`) proposes the stroke and fill
   colour macros and the named options. It may open up to 3 controls to see what they reveal.
   Steps name controls by role and name; coordinates are never accepted. Every control is found
   in a fresh readback, with the exact role.
2. **Prove it.** One test shape per tool, in red with a blue fill, goes in a scratch box. The
   box is the canvas minus every control cluster the active tool shows. A judge call compares
   the before and after images. Only tools whose test is visible, and colours that come out
   right, enter the **capability card**. The tests are then undone (exact frame-hash equality)
   and the tool reset. The card lists only what was proved.
3. **Compose once.** One high-effort Claude call with adaptive thinking (`Composer`, retried at
   medium effort if it gives nothing drawable). It plans the whole scene as layers from back to
   front: each element has a tool, points, stroke, fill and options, all from the card. Parsing
   then:
   - drops unproved tools and options;
   - clamps points to the canvas, and keeps the points of rounded lines 30 px inside it;
   - drops repeated points;
   - caps the scene at 80 elements of 60 points.
4. **Draw layer by layer.** Each element is one C-2 batch (RFC 0010: its own changes never make
   it stale). Colour steps run only when the colour changes, since styles are sticky. A layer is
   checked against its before image (`LayerChecker`), and missing elements are redrawn once.
   Repair is **additive**: undo-based repair overshot and erased earlier layers, so nothing is
   undone. Wrong or stray marks are reported, not undone.
5. **Hand back.** The planner's first turn gets a note: what was drawn, and how each layer
   checked. It then finishes or fixes only what is missing. All phase model calls are
   `model_call` rows (role `planner`, call ids `-dN`) billed to the run. Commands are ordinary
   C-2 commands in the trace.

`[loop] compose_drawings` (default true) turns the phase off.

## Results (Claude Sonnet 5.5, headless Chromium, excalidraw.com)
- 3 runs of `draw a detailed landscape with a house`. All succeeded, in 230-232 s, at
  0.262-0.272 USD each.
  - 954-1018 commands per run, 98.3-99.0% succeeding first time, 100% after stale retries,
    0 failed.
  - 77-80 elements in 6-7 layers.
  - Claude judge against the owner's 12-item rubric: 12, 12 and 8. The 8 came from rounded hill
    outlines spilling past the frame, which led to the 30 px inset in point 3.
- Two more runs on later code: m4 (0.318 USD, 10/12: no birds, and the first inset also moved
  an open sun ray, now fixed) and m5 on the final code (244 s, 0.283 USD, 99.0%, 12/12).
- The same code on the self-written fixture `bench/fixtures/web/canvas.html`: 78 elements, 8 of
  8 layers ok, 749 of 751 commands, 178 s, 0.24 USD. The judge scored 12/12. This shows the
  explore phase is not tied to Excalidraw.

## Consequences
- A drawing costs about 0.27 USD and 4 minutes, against seconds for a form. The compose call
  takes about half the cost and 2 minutes.
- Headed Chrome on macOS sometimes does not paint the canvas, or shows popups late, while its
  window is not in front. Explore then proves no tools, or only text. The phase reports this
  ("no tool passed its test") instead of drawing blind, and controls are looked for for 2.5 s.
  The fix belongs in the executor's launch flags (A-4). Measurements here are headless.
- A fixed pixel inset is a heuristic. An app whose curves overshoot more needs the explore
  test to measure the overshoot.
