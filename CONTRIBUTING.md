# Contributing

Read `docs/handover/handover.md` first. It defines decisions (D-n), contracts (C-n), agents (A-n),
waves (W-n), gates (G-n) and risks (R-n). Cite those IDs in commits and pull requests.

- Branch: `agent/a<n>-<short-topic>`. Never commit to `main`.
- Pull request title: `[A-2] Command queue with freshness check (C-1, C-3)`.
- Edit only paths you own (see `CODEOWNERS` and the repo layout table). For anything else open an
  issue titled `[request A-n] ...`.
- Never edit generated code (`executor/internal/proto/`, `brain/anydive/proto/`, `shims/macos/Sources/Proto/`). Run `make gen`.
- Contract changes go through `proto/rfcs/NNNN-title.md` (D-14).
- `make setup && make lint && make test` must pass before you ask for review.
- Clean-room rule (D-1): never read, fetch or copy code from clients of OpenAI's private Skydive protocol.
