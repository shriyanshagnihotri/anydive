# ADR-0003: A small self-written code generator for the contract types

- Status: accepted
- Date: 2026-12-20
- Agent: A-1
- Related: D-2, D-3, D-14, C-1, C-2, C-3, C-7

## Context
Go, Python and Swift must share one set of types generated from `proto/schemas`, stamped with the
schema version, and CI must fail when they are stale. Third-party generators (quicktype,
datamodel-code-generator, go-jsonschema) each cover one or two languages, produce different shapes
for the same union, and bring large dependency trees to audit under D-2.

## Decision
- `tools/codegen/` holds a stdlib-only Python generator: `schema_ir.py` reads the schemas into a
  small IR, `emit_go.py`, `emit_py.py` and `emit_swift.py` write code, `gen.py` drives them,
  `validate.py` checks schemas and examples with `jsonschema` first. Entry point
  `tools/codegen/gen.sh` (run by `make gen`); it runs in the brain's uv environment. Go output is
  passed through `gofmt`. `gen.py --check` fails when any output on disk differs.
- Supported schema subset (anything else fails loudly): titled objects and string enums become
  named types; untitled definitions are inlined; properties may be primitives, arrays, maps
  (`additionalProperties`) or raw objects. A union is an `allOf` item
  `if {D: const V} then {P: $ref T}`: field P is kept raw and each language gets a decoder
  (`DecodeBody()` in Go, `decode_body()` in Python, `decodeBody()` returning an enum in Swift).
  Optional fields are omitted on the wire, never null.
- Outputs, all starting with a "Code generated ... DO NOT EDIT." header and the schema version:

  | Output | Language |
  | --- | --- |
  | `executor/internal/proto/types.go`, `examples_test.go` | Go package `proto` |
  | `brain/anydive/proto/__init__.py`, `test_examples.py` | pydantic v2 models, `StrEnum`s |
  | `shims/macos/Sources/Proto/Proto.swift` | Swift library target `Proto` |
  | `shims/macos/Tests/ProtoTests/ExamplesTests.swift` | Swift test target `ProtoTests` |
  | `mocks/executor/internal/proto/` | Second Go copy for the mock executor (below) |

- The generated tests round-trip every file in `proto/examples/` through the generated types, so
  `make test` proves the types match the schemas in all three languages.
- Swift files carry `// swift-format-ignore-file`; `ruff` and `mypy` already exclude
  `anydive/proto`.
- The mock executor lives in its own Go module, `mocks/executor`, because Go's `internal` rule
  forbids it from importing `executor/internal/proto`. The generator writes a byte-identical second
  copy of the Go types into `mocks/executor/internal/proto/`. `make gen-check` diffs only the three
  original directories, so `tests/conformance/run.sh` also runs `gen.py --check`, which covers
  every output including the mock copy and the Swift test.

## Consequences
Adding a schema construct means extending `schema_ir.py` and the three emitters, which is a few
lines each. A-0 may add `mocks/executor/internal/proto` and `shims/macos/Tests/ProtoTests` to the
`gen-check` diff; until then `make conformance` guards them. Nobody edits generated files.
