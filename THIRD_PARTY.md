# Third-party components

Per decision D-2, third-party code is accepted only under MIT, BSD or Apache 2.0.
Every direct dependency is listed here with its licence. Update this file in the same pull request that adds a dependency.

| Component | Used by | Licence | Notes |
| --- | --- | --- | --- |
| jsonschema (+ attrs, referencing, rpds-py, jsonschema-specifications) | `brain` dev group: schema and example validation, conformance kit (A-1) | MIT | Python |
| PyYAML | `brain` dev group: conformance scenario files (A-1) | MIT | Python |
| types-PyYAML | `brain` dev group: type stubs for mypy (A-1) | Apache-2.0 | Python, typing only |
| websockets | `brain` dev group: mock brain and conformance runner client (A-1) | BSD-3-Clause | Python |
| types-jsonschema | `brain` dev group: type stubs for mypy (A-1) | Apache-2.0 | Python, typing only |
| github.com/gorilla/websocket | `mocks/executor` (A-1 mock executor) | BSD-2-Clause | Go |
