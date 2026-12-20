# Contracts

Every AnyDive component meets the others through a versioned contract, C-1 to C-11. Where a contract
has been made machine-readable, the files under [`proto/`](../proto/README.md) are authoritative; the
others are defined by the code and docs in the table below. The prose specification they started from
was part of the internal build handover, which is kept privately ([Project plan and decisions](project.md)).

The contract version is in [`proto/VERSION`](../proto/VERSION).

## The eleven contracts

| ID | Contract | Machine-readable form | Owner |
| --- | --- | --- | --- |
| C-1 | Wire protocol between brain and executor | [`proto/schemas/envelope.schema.json`](../proto/schemas/envelope.schema.json), [`proto/schemas/c1/`](../proto/schemas/c1) | A-1 |
| C-2 | Command set and arguments | [`proto/schemas/c2/`](../proto/schemas/c2) | A-1 |
| C-3 | Result statuses and error codes | [`proto/schemas/c3/codes.schema.json`](../proto/schemas/c3/codes.schema.json) | A-1 |
| C-4 | Target plugin interface (Go) | [`executor/targets/target.go`](../executor/targets/target.go) | A-1 with A-2 |
| C-5 | Shim protocol between Go and Swift | Prose only so far | A-1 with A-3 |
| C-6 | Brain interfaces (Python) | [`brain/anydive/interfaces/`](../brain/anydive/interfaces) | A-1 with A-5 |
| C-7 | Trace schema | [`proto/schemas/c7/trace_event.schema.json`](../proto/schemas/c7/trace_event.schema.json) | A-1 with A-8 |
| C-8 | Policy file and gate decisions | Prose only so far | A-7 |
| C-9 | Configuration and environment | [`brain/anydive/config.py`](../brain/anydive/config.py), documented in [Configuration](configuration.md) | A-0 |
| C-10 | CLI commands and MCP tools | MCP tool input schemas in [`brain/anydive/mcp/specs.py`](../brain/anydive/mcp/specs.py); CLI documented in the [CLI reference](cli.md) | A-10 |
| C-11 | Metric names and definitions | Prose only so far | A-9 |

Decisions taken where the prose was silent are recorded in the
[architecture decision records](adr/0002-wire-protocol-details.md) under `docs/adr/`.

## Examples

[`proto/examples/messages/`](../proto/examples/messages) holds one valid example of every C-1 message, in
the order a session would send them. [`proto/examples/invalid/`](../proto/examples/invalid) holds messages
that must be rejected. Both are checked by `make gen`.

## Generated types

`make gen` validates every schema and example, then generates Go, Python and Swift types from the schemas
(the generator is in [`tools/codegen/`](../tools/codegen)). Generated code lives in
`executor/internal/proto/`, `brain/anydive/proto/` and `shims/macos/Sources/Proto/`. Nobody edits it by
hand. CI runs `make gen-check` and fails when generated code is out of date.

## Testing against the contracts

The mocks and the conformance kit let every component be built and tested before its counterpart exists:

- A mock executor ([`mocks/executor/`](../mocks/executor)) with a scripted fake screen, and switches that
  break one rule at a time.
- A mock brain ([`mocks/brain/`](../mocks/brain)) that replays scenarios and records the traffic.
- The conformance kit ([`tests/conformance/`](../tests/conformance/README.md)), which checks an executor
  against C-1 to C-3.

```sh
make conformance
```

runs the kit against the mock executor, then checks that it catches every deliberately broken rule.

## Proposing a change

Contracts change only through a short RFC (D-14). The process is in
[`proto/rfcs/README.md`](../proto/rfcs/README.md). In short:

1. Copy the template to `proto/rfcs/NNNN-short-title.md` with the next free number.
2. Open a pull request containing only the RFC, with status `proposed`. A-1 reviews it.
3. Additive changes (a new optional field, a new enum value readers may ignore, a new message type) bump
   the minor version. Breaking changes need the owner's approval.
4. A-1 then updates the schemas, examples, generated types, mocks and conformance kit.

See also the [contributor guide](contributing.md#proposing-a-contract-change).
