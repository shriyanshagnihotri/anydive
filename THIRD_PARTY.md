# Third-party components

Per decision D-2, third-party code is accepted only under MIT, BSD or Apache 2.0.
Every direct dependency is listed here with its licence. Update this file in the same pull request that adds a dependency.

| Component | Used by | Licence | Notes |
| --- | --- | --- | --- |
| jsonschema (+ attrs, referencing, rpds-py, jsonschema-specifications) | `brain` runtime: bench task validation for `anydive bench` (A-9, A-10); dev group: schema and example validation, conformance kit (A-1) | MIT | Python |
| PyYAML | `brain` runtime: C-8 policy files (A-7); dev group: conformance scenario files (A-1) | MIT | Python |
| types-PyYAML | `brain` dev group: type stubs for mypy (A-1) | Apache-2.0 | Python, typing only |
| websockets | `brain` runtime: executor client (A-5); dev group: mock brain and conformance runner (A-1) | BSD-3-Clause | Python |
| anthropic | `brain` runtime: Anthropic provider and Claude planner (A-5) | Apache-2.0 | Python, official Anthropic SDK |
| anthropic's dependencies: httpx2, httpcore2 (BSD-3-Clause); anyio, jiter, docstring-parser, truststore, h11 (MIT); sniffio (MIT OR Apache-2.0); idna (BSD-3-Clause); opentelemetry-api (Apache-2.0) | `brain` runtime, via anthropic (A-5) | as listed | Python, transitive |
| httpx2 | `brain` runtime: OpenRouter / OpenAI chat provider and Decisions API client (A-6); already present via anthropic | BSD-3-Clause | Python, now a direct dependency |
| types-jsonschema | `brain` dev group: type stubs for mypy (A-1) | Apache-2.0 | Python, typing only |
| github.com/gorilla/websocket | `mocks/executor` (A-1 mock executor); `executor` runtime: C-1 WebSocket server (A-2) | BSD-2-Clause | Go |
| github.com/chromedp/chromedp | `executor/targets/browser` (A-4): DevTools client | MIT | Go |
| github.com/chromedp/cdproto | `executor/targets/browser` (A-4): generated DevTools protocol types | MIT | Go |
| github.com/go-json-experiment/json | `executor` via cdproto (A-4) | BSD-3-Clause | Go, transitive |
