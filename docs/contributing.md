# Contributor guide

AnyDive is pre-release. The code is being written by several Claude Code sessions in parallel, each one an
"agent" with a numbered brief, under the plan in the [handover](handover/handover.md). The same structure
works for human contributors, and this page explains it. The short version is in
[`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Set up

You need:

- Go, at the version in [`executor/go.mod`](../executor/go.mod).
- [uv](https://docs.astral.sh/uv/), which installs Python 3.12 or later and the brain's dependencies.
- On macOS, Swift (Xcode or the command-line tools) for the macOS shim. On other systems the Swift steps
  are skipped.
- GNU Make.

Then, from the repo root:

```sh
make setup   # Go modules and the Python environment
make lint    # gofmt, go vet, ruff, mypy, swift format, and the image check
make test    # unit tests for Go, Python and Swift
make conformance
```

`make help` lists every target. The ones you will use most:

| Target | Does |
| --- | --- |
| `make setup` | Downloads Go modules and creates the Python environment with `uv sync` |
| `make gen` | Regenerates Go, Python and Swift types from `proto/` |
| `make gen-check` | Fails when any generated output is out of date |
| `make lint` | Lints and format-checks all languages, and checks that images live only in allowed folders |
| `make test` | Unit tests for all languages |
| `make conformance` | Runs the conformance kit against the mock executor |
| `make e2e` | End-to-end checks that need no OS permissions |
| `make build` | Builds the executor (and the shim on macOS) into `bin/` |

Tests that need macOS screen recording or accessibility permission are marked `needs_permission` and are
skipped in CI.

## Path ownership

Every path in the repo has exactly one owner (D-13). The owners are listed in the
[repo layout table](handover/handover.md#repo-layout-and-path-ownership) and in
[`CODEOWNERS`](../CODEOWNERS). For example, `executor/` belongs to the executor core, `brain/anydive/safety/`
to the safety work, and `README.md` and `docs/` to documentation.

For a human contributor this means:

- Keep a pull request inside one owner's paths where you can. It is then reviewed against one brief and
  one set of contracts.
- If your change needs something in another area, open an issue titled `[request A-n] ...` addressed to
  that area's owner, and work against a local stub meanwhile.
- Never edit generated code. Run `make gen` instead.
- Never weaken a test that belongs to another area to make yours pass.
- Build against the mocks rather than waiting for another component.

## Pull requests

- Branch from `main`. Agents use `agent/a<n>-<topic>`; humans may use any descriptive name.
- Title: what it does, and the IDs it touches, for example
  `[A-2] Command queue with freshness check (C-1, C-3)`.
- Keep it to one deliverable, ideally under about 600 changed lines.
- `make lint` and `make test` pass, and CI is green.
- Cite IDs from the handover (D-n decisions, C-n contracts, R-n risks) in commits and pull requests.
- No secrets, keys, personal paths or recorded screen content in the diff. Images belong only in
  `assets/`, `bench/fixtures/` and `docs/`; CI checks this.

## Proposing a contract change

The contracts in [`proto/`](../proto/README.md) are shared by every component, so they change only through
an RFC (D-14):

1. Copy the template from [`proto/rfcs/README.md`](../proto/rfcs/README.md) to
   `proto/rfcs/NNNN-short-title.md`, using the next free number.
2. Fill in the problem, the change, who is affected and the migration.
3. Open a pull request containing only the RFC, titled `[A-n] RFC NNNN: <title> (C-n)`, with status
   `proposed`.
4. A-1, the contracts owner, accepts or rejects it. Breaking changes also need the owner's approval.
5. A-1 updates the schemas, regenerates the types and updates the mocks and conformance kit.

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

Docs live in `docs/` and are checked for broken relative links and anchors in CI. Every command and
config key in the docs must exist in the code on `main`; describe planned features as planned.
