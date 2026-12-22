# Changelog

## 0.1.3 (2026-12-22)

- **macOS: frames arrive sooner.** The helper now sends raw pixels instead of PNG in base64. On a
  real 4096x2304 desktop a frame is usable a median 78 ms after capture instead of 146 ms. With a
  synthetic photo wallpaper, PNG's bad case, it is 33-63 ms instead of 460-510 ms, with 7-10 times
  less executor CPU per frame. An older helper or executor still works, with PNG
  ([ADR-0022](docs/adr/0022-binary-frames-and-capture-age.md)). Whole tasks are not measurably
  faster: the model call is most of each turn, and R-1 is still not met on macOS
  ([G-1 notes](docs/gates/g1.md)).
- **macOS: frames carry their real capture time.** They were stamped after decoding, so a screen
  from before an action could pass for one that shows its result. The last image is also no longer
  repeated as current while a newer one is arriving.
- **Idle screens cost less.** The executor no longer hashes the same image again on every tick.
- **`loop.think_targets` applies with a fast executor or fast planner too.** With
  `loop.executor_model` or `loop.fast_planner` in use, Claude ignored the setting and always thought.
- **Bench: an open menu no longer hangs the cleanup.** An app with a menu open answers no
  AppleScript, so a run that ended that way waited 60 s and counted as failed, and the stuck command
  could still act during the next run. The new `close_documents` step closes the menu first and sends
  the close only once the app answers. A step's command that times out is now killed.

## 0.1.2 (2026-12-21)

- **New home.** The repository moved to [test-zeus-ai/anydive](https://github.com/test-zeus-ai/anydive)
  and the docs to [test-zeus-ai.github.io/anydive](https://test-zeus-ai.github.io/anydive/). The Go
  module paths changed to `github.com/test-zeus-ai/anydive/...`. Old GitHub links redirect.
- **One-line install.** `curl -fsSL https://raw.githubusercontent.com/test-zeus-ai/anydive/main/install.sh | sh`
  clones the latest release into `~/.anydive/src`, builds it, installs the `anydive` command and
  creates `~/.anydive/env`. Run it again to update; `ANYDIVE_REF` pins a version. Tested on macOS and
  in a Debian container.
- **Screenshots.** The README and the docs site show a recorded run, its trace report and a bench
  report, all from synthetic content (`assets/screenshots/`).
- **Essay.** An image at the top, used with permission.
- **Trace report.** The outcome badge's label was green on green; it is white again.

## 0.1.1 (2026-12-21)

- **Essay.** [It feels the same. It does not feel special.](docs/essays/same-not-special.md)

- **Safety gate: app-scoped preapprovals work.** A `preapproved` entry with `apps` only matched
  `launch` commands, so a Save click in TextEdit that the risk check called `submit_form` was
  denied under the bench policy, which preapproves it there. The gate now also uses the app the
  executor is acting in.
- **macOS: faster planning.** On macOS the Claude planner now plans with thinking off. On
  `r1-macos` ×10 the median gap between bursts fell from 4815 ms to 2787 ms and the first action
  from 3.6 s to 2.1 s, at a slightly lower cost. New setting `loop.think_targets` (default
  `["browser"]`) lists the targets where Claude still thinks.
- **Safety gate on Sonnet.** The risk check asked for thinking off with a value Sonnet rejects, so
  a gate on Sonnet failed every call and fell back to the rules alone. Each provider now maps "off"
  to what its model accepts. The default gate (Haiku) was not affected.
- **macOS: no typing into the wrong app.** When a click brings another app to the front, the keys
  and text planned with it are refused once and the planner looks again, so text meant for one app
  is never typed into another (RFC 0011 amendment). Found in a live run where a click meant for a
  TextEdit document landed on a chat window beside it.
- **Contracts 0.1.6.** C-7 `ModelRole` gains `repair` (RFC 0007): a planner turn made after a
  declared done whose checks did not pass. The loop already wrote it once the role existed, so
  repair turns now show as their own row in traces and bench reports.
- **Drawing.** After exploring an app's tools, the explorer judges "canvas clean" on the drawing
  area only, pixel by pixel with a little tolerance, instead of the whole frame's hash. A tool left
  highlighted or a panel left open no longer counts as a mark left behind, and undo stops as soon
  as the canvas is back, so it never undoes past the tests.
- **macOS: keep the app in front.** When another app comes to the front on its own during a run
  (a notification, a popup), the executor brings the app it is working in back, without input
  events, instead of letting the planner continue in the other app (RFC 0011, new C-5 method
  `window.activate`). Human input still wins: after a takeover the app you chose is kept.
- **Evidence.** `r1-macos` re-run with the fast planner on macOS after these fixes: 9/10, median
  gap 5435 ms, slower than Claude alone (4815 ms) because Qwen still hands over 28 times in 10 runs.
  The fast planner stays off on macOS.
- **macOS fast planner.** Steps are grounded with the accessibility tree, `type` without a target
  types into the focused element, and the fast prompt has Mac hints (format while typing, Save As).
  "Empty document area" is no longer taken for an irreversible step.

- **Fast planner.** A fast-planner step that clicks Delete, Remove, Trash, Discard, Clear or similar
  is not run: Claude takes over and keeps control to the end of the run (`irreversible` handover).
  Fixes the one G-2 failure, where Qwen deleted unfinished to-dos after the task was done.
- **Docs.** [Setting up your Mac](docs/macos-setup.md): every macOS setting for the `macos` target.
- **Evidence.** First live R-1 measurement on macOS (`r1-macos`, 10/10 runs): median gap 4815 ms with
  Claude, 4098 ms with the fast planner, so R-1 (2.0 s) is not met on macOS yet. Desktop-mode
  conformance on a real Mac: 17/17.
- **CI.** `main` is protected (pull request and all nine checks required); actions moved to their
  Node 24 versions.

## 0.1.0 (2026-12-21)

First public release. AnyDive is an independent, educational open-source project (see the README's
Disclaimer).

- **Targets.** A browser target (Chromium over the DevTools Protocol, headless or headed, Retina-aware)
  and a macOS target (Swift helper: capture, input, accessibility readback, several displays, stop key).
- **Executor.** A local Go executor that runs batched commands, rejects stale or superseded work, hands
  control back when you touch the mouse or keyboard, and drags along paths.
- **Planners.** Claude by default; a fast planner (Qwen first, Claude when it is unsure), named-step fast
  executor, verify-and-repair at done, derived success checks, and a drawing phase that explores an app,
  composes a scene and draws it in checked layers.
- **Safety.** Policy files, approvals and hand-off cards, no typing of secrets, capture exclusions, a model
  risk check and a red-team suite.
- **Traces.** SQLite per run, optional frames, redacted JSON-lines and HTML export.
- **Surfaces.** The `anydive` CLI, an MCP server and a Claude Code plugin; voice and ⌥Space summon on
  macOS 26.
- **Evidence.** Gates G-0, G-1 and G-2 (browser bench 219/220, median burst gap 1364 ms with the
  shipping configuration). See `docs/gates/`.

Known limits: R-1 on macOS is not yet measured on a multi-step task; Qwen as the fast planner can repeat
clicks on a list that moves (one bench failure in G-2).
