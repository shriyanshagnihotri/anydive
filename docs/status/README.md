# Status board

One line per agent. Each agent keeps `docs/status/a<n>.md` current (working agreement, [Contributor guide](../contributing.md)).
A-0 refreshes this table when merging.

| Agent | Name | Wave | State | Latest | Next |
| --- | --- | --- | --- | --- | --- |
| A-0 | Lead and integrator | W-0 | in progress | G-0 passed; W-1 and W-2 work integrated on `main` up to #96 | judge G-1, go-public checklist |
| A-1 | Contracts | W-0 | done (on request) | A-1.1–A-1.7 merged (#2–#4, #6–#8); RFCs 0001–0005, 0009 and 0010 accepted, `proto/VERSION` 0.1.5 | decide RFCs 0006, 0007 and 0008 (code for 0006 and 0008 already merged) |
| A-2 | Executor core | W-1 | merged | session server, frame pipeline, queue, `anydive-executor` (#16, #25, #26, #33) | on request |
| A-3 | macOS target | W-1 | in progress | overlay, cards and hand-off (#74, #88), G-1 macOS evidence (#93), desktop-safe kit and `r1-macos` suite (#95) | run `r1-macos` and the kit's desktop mode on the Mac, once the owner says ready |
| A-4 | Browser target | W-1 | merged | browser target and container (#22, #34), URL readback (RFC 0004, #63), form target (RFC 0008, #85), drag path and own-batch freshness (RFC 0009, 0010, #96) | on request |
| A-5 | Brain loop | W-1 | merged | executor client, Claude planner, loop and `run_task` (#13, #19, #27, #31) | on request |
| A-9 | Bench | W-1 | merged | runner, drivers, report, regression mode and `bench-smoke` CI (#18, #32, #37) | live `r1-macos` numbers with A-3 |
| A-11 | Docs and brand | W-1 | merged | README, docs refresh, CLI reference, examples, provenance, brand (#87, #89–#91) | keep docs matching `main` |
| A-6 | Providers and router | W-2 | merged | providers, router, fast planner, verify-and-repair (ADR-0015–ADR-0019); G-1 browser evidence 220/220 (#86) | on request |
| A-7 | Safety | W-2 | merged | policy engine, approvals, budgets, red-team suite, risk check (#76, #77, #81, #83) | RFC 0006 decision (A-1) |
| A-8 | Verify and trace | W-2 | merged | oracles, SQLite trace store, recording, HTML report, metrics (#42, #70, #73, #75, #80) | on request |
| A-10 | Surfaces | W-2 | merged | CLI, doctor, executor lifecycle, MCP server, Claude Code plugin (#78, #79), fixes (#92) | on request |
| A-12 | Docs site | 0.1 | merged | GitHub Pages site (MkDocs Material), #97, #99 | switch Pages on when the repo is public |
| A-13 | Voice | 0.1 (ADR-0014) | merged | ADR-0014, voice helper and `anydive.voice` (#50, #53, #55, #56) | on request |

## Gates

| Gate | State | Report |
| --- | --- | --- |
| G-0 | passed 2026-12-20 | [g0.md](../gates/g0.md) |
| G-1 | open: browser half met (220/220, median burst gap 1717 ms); macOS evidence run done (TextEdit 10/10 with Claude and with the fast planner), R-1 on macOS waits for the `r1-macos` live run | [g1.md](../gates/g1.md) |
| G-2 | passed 2026-12-21 (shipping configuration: 219/220, median burst gap 1364 ms, red team holds, traces complete, clean install) | [g2.md](../gates/g2.md) |
