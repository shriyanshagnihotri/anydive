# Contributing

Read [`docs/project.md`](docs/project.md) first. It summarises the decisions (D-n), agents (A-n),
waves (W-n), gates (G-n) and risks (R-n); contracts (C-n) are in [`docs/contracts.md`](docs/contracts.md).
Cite those IDs in commits and pull requests.

- Branch: `agent/a<n>-<short-topic>`. Never commit to `main`.
- Pull request title: `[A-2] Command queue with freshness check (C-1, C-3)`.
- Edit only paths you own (see `CODEOWNERS`). For anything else open an
  issue titled `[request A-n] ...`.
- Never edit generated code (`executor/internal/proto/`, `brain/anydive/proto/`, `shims/macos/Sources/Proto/`). Run `make gen`.
- Contract changes go through `proto/rfcs/NNNN-title.md` (D-14).
- `make setup && make lint && make test` must pass before you ask for review.
- Clean-room rule (D-1): never read, fetch or copy code from clients of OpenAI's private Skydive protocol.
