# proto

Machine-readable contracts, owned by A-1 (D-14). These files are authoritative for C-1, C-2, C-3
and C-7; [`docs/contracts.md`](../docs/contracts.md) lists every contract, and
`docs/adr/0002-wire-protocol-details.md` records every decision taken where the original prose was
silent.

| Path | Holds |
| --- | --- |
| `VERSION` | The single contract version. Every schema's `x-anydive-version` must equal it |
| `schemas/envelope.schema.json` | C-1 envelope and the message type to body mapping |
| `schemas/c1/` | One body schema per C-1 message |
| `schemas/c2/` | C-2 command (the `command` body) and the argument object of every type |
| `schemas/c3/codes.schema.json` | C-3 statuses and error codes, and C-1 protocol error codes |
| `schemas/c7/trace_event.schema.json` | C-7 trace rows, one `TraceEvent` per row |
| `examples/` | Valid examples (`messages/`, `trace/`) and examples that must fail (`invalid/`) |
| `rfcs/` | Contract change requests |

Schemas are JSON Schema draft 2020-12. `make gen` validates every schema and example, then
regenerates the Go, Python and Swift types. Do not edit generated code.

Versioning: additive changes bump the minor version, breaking ones need the owner's approval. The
envelope's `v` is the major version.
