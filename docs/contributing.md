# Contributor guide

AnyDive is pre-release and private. The code is written by several Claude Code sessions in parallel, each
one an "agent" with a numbered brief, under the plan in the [handover](handover/handover.md). The same
structure works for human contributors, and this page explains it. The short version is in
[`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Set up

You need:

- Go, at the version in [`executor/go.mod`](../executor/go.mod).
- [uv](https://docs.astral.sh/uv/), which installs Python 3.12 or later and the brain's dependencies.
- On macOS, Swift (Xcode or the command-line tools) for the macOS shim. On other systems the Swift steps
  are skipped.
- GNU Make.
- Google Chrome or Chromium, for the browser target and its tests.

Then, from the repo root:

```sh
make setup        # Go modules and the Python environment
make build        # bin/anydive-executor, and bin/anydive-shim on macOS
make lint         # gofmt, go vet, ruff, mypy, swift format, the image check and the docs check
make test         # unit tests for Go, Python and Swift
make conformance  # the conformance kit against the mock executor and the executor with a fake target
```

To use the `anydive` command from your checkout, install it in editable mode:
`uv tool install --editable ./brain`. It then finds `bin/anydive-executor` and the bench in the
checkout. The [README quick start](../README.md#quick-start-browser) runs a first task.

CI on GitHub is currently unavailable (an account billing limit), so pull requests are merged on local
checks. Run the full set above before asking for review, and say in the pull request what you ran.

`make help` lists every target. The ones you will use most:

| Target | Does |
| --- | --- |
| `make setup` | Downloads Go modules and creates the Python environment with `uv sync` |
| `make gen` | Regenerates Go, Python and Swift types from `proto/` |
| `make gen-check` | Fails when any generated output is out of date |
| `make lint` | Lints and format-checks all languages, checks that images live only in allowed folders, and runs `make docs-check` |
| `make docs-check` | Checks links and anchors in README, `docs/` and `examples/`, every `anydive.toml` key and variable in [Configuration](configuration.md) against the loader, and every `anydive` command line against the parser |
| `make docs-cli` | Regenerates the [CLI reference](cli.md) from the parser |
| `make docs-site` | Builds the docs site into `site/` with `mkdocs build --strict` (needs the network the first time, to fetch the pinned packages) |
| `make docs-serve` | Serves the docs site at http://127.0.0.1:8000 and rebuilds it on every change |
| `make test` | Unit tests for all languages |
| `make conformance` | Runs the conformance kit against the mock executor and the executor with its fake target |
| `make e2e` | End-to-end checks that need no OS permissions |
| `make build` | Builds the executor (and the shim on macOS) into `bin/` |

Tests that need macOS screen recording or accessibility permission are marked `needs_permission`, and tests
that call a real model provider are marked `live`. Both are skipped by default. Live tests and live runs
use only the synthetic fixtures in `bench/fixtures/`; load keys in a subshell so they never reach your
shell's environment: `( set -a; . ~/.anydive/env; set +a; <command> )`.

## Path ownership

Every path in the repo has exactly one owner (D-13). The owners are listed in the
[repo layout table](handover/handover.md#repo-layout-and-path-ownership) and in
[`CODEOWNERS`](../CODEOWNERS). For example, `executor/` belongs to the executor core, `brain/anydive/safety/`
to the safety work, and `README.md`, `docs/`, `assets/` and `examples/` to documentation.

The idea is that many people (or agents) can work at once without stepping on each other: each area is
built against the shared contracts and the mocks, not against another area's unfinished code, and each
change is reviewed against one brief. For a human contributor this means:

- Keep a pull request inside one owner's paths where you can.
- If your change needs something in another area, open an issue titled `[request A-n] ...` addressed to
  that area's owner, and work against a local stub meanwhile.
- If you find that the docs and the code disagree, the code on `main` is the truth for now: open an issue
  for the code's owner rather than changing their code to match the docs.
- Never edit generated code (`executor/internal/proto/`, `brain/anydive/proto/`,
  `shims/macos/Sources/Proto/`). Run `make gen` instead.
- Never weaken a test that belongs to another area to make yours pass.
- Build against the mocks rather than waiting for another component.
- Keep `docs/status/a<n>.md` current if you work under an agent's brief, so the next session can resume.

## Pull requests

- Branch from `main`. Agents use `agent/a<n>-<topic>`; humans may use any descriptive name.
- Title: what it does, and the IDs it touches, for example
  `[A-2] Command queue with freshness check (C-1, C-3)`.
- Keep it to one deliverable, ideally under about 600 changed lines.
- `make build`, `make gen-check`, `make lint` and `make test` pass locally, and CI is green when it runs.
- Cite IDs from the handover (D-n decisions, C-n contracts, R-n risks) in commits and pull requests.
- No secrets, keys, personal paths or recorded screen content in the diff. Images belong only in
  `assets/`, `bench/fixtures/` and `docs/`; `make lint` checks this. Never commit real screen content
  (R-8): fixtures are synthetic.

## Proposing a contract change

The contracts in [`proto/`](../proto/README.md) are shared by every component, so they change only through
an RFC (D-14). An RFC is needed for any change to a schema in `proto/schemas/`, or to the meaning of a
message, status or error code even when the schema is unchanged.

1. Copy the template from [`proto/rfcs/README.md`](../proto/rfcs/README.md) to
   `proto/rfcs/NNNN-short-title.md`, using the next free number.
2. Fill in the problem, the change, who is affected and the migration, and say whether it is additive
   or breaking.
3. Open a pull request containing only the RFC, titled `[A-n] RFC NNNN: <title> (C-n)`, with status
   `proposed`, and add it to the index in `proto/rfcs/README.md`.
4. A-1, the contracts owner, accepts or rejects it. Additive changes bump the minor version. Breaking
   changes also need the owner's approval, and more than two after G-0 trigger a contract review (R-4).
5. A-1 updates the schemas, runs `make gen`, and updates the mocks and the conformance kit. Everyone else
   picks up the new generated types from `main`.

Accepted so far: RFCs 0001 to 0006, [0008](../proto/rfcs/0008-form-target-on-dom-readback.md) (form
target on `dom` readback), [0009](../proto/rfcs/0009-drag-path.md) (drag along a path) and
[0010](../proto/rfcs/0010-batch-own-changes-not-stale.md) (a batch's own changes do not make it stale);
`proto/VERSION` is 0.1.5. **RFC [0007](../proto/rfcs/0007-repair-model-role.md) (a `repair` model role)
is proposed**: the loop falls back to the planner role until the configuration loader accepts `repair`.

More in [Contracts](contracts.md).

## Ground rules

- **Clean room (D-1).** Never read, paste or adapt code from clients of OpenAI's private Skydive protocol,
  and never call a ChatGPT endpoint. See [Provenance](provenance.md).
- **Licences (D-2).** The project is Apache 2.0. Third-party code only under MIT, BSD or Apache 2.0,
  recorded in [`THIRD_PARTY.md`](../THIRD_PARTY.md) in the same pull request.
- **No real accounts.** Never run AnyDive against real accounts, payment pages or production systems
  during development. Use the fixtures in `bench/fixtures/`.
- **No secrets typed or logged.** Never type or log a password, key or token through the executor.
- **Security issues** go privately to the owner, as described in [`SECURITY.md`](../SECURITY.md).

## Documentation

Docs live in `README.md`, `docs/` and `examples/`. `make docs-check` checks them offline: links and
anchors, configuration keys against `brain/anydive/config.py`, and `anydive` commands against the parser.
Every command and config key in the docs must exist in the code on `main`. Do not describe features that
have not merged, and do not compare AnyDive with other products using numbers the bench has not produced.

The docs site (MkDocs Material, configured in `mkdocs.yml`) publishes these same files; nothing is copied.
`tools/docs-site/hooks.py` mounts them at their repo paths, so relative links work on GitHub and on the
site alike, and links to code become links to GitHub. `docs/site/` holds only the landing page, the
decision record and licence pages (filled in at build time), the styles and the font. To add a page, add
it to `nav` in `mkdocs.yml`; files under `docs/handover/` stay off the site. `make docs-site` must pass
with no warnings, and the `pages` workflow publishes the site from `main`.
