# Third-party components

Per decision D-2, third-party code is accepted only under MIT, BSD or Apache 2.0.
Every direct dependency is listed here with its licence. Update this file in the same pull request that adds a dependency.

| Component | Used by | Licence | Notes |
| --- | --- | --- | --- |
| jsonschema (+ attrs, referencing, rpds-py, jsonschema-specifications) | `brain` runtime: bench task validation for `anydive bench` (A-9, A-10); dev group: schema and example validation, conformance kit (A-1) | MIT | Python |
| pydantic (+ pydantic-core, annotated-types, typing-inspection: MIT; typing-extensions: PSF-2.0) | `brain` runtime: generated contract types (`anydive.proto`), trace model, executor client (A-1, A-5, A-8); also required by anthropic | MIT | Python. typing-extensions is transitive and under PSF-2.0, which is outside D-2's list; accepted by A-0 on 2026-12-21 (permissive, OSI-approved, Apache-2.0-compatible, transitive only, not vendored) |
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

Not dependencies of AnyDive, listed because their output or files are in the repo:

| Component | Used by | Licence | Notes |
| --- | --- | --- | --- |
| Pillow 13.0.0 | `assets/brand/build.py` only, run by hand with `uv run --with` (A-11.1); not installed by `make setup` | HPND (MIT-CMU) | Build tool for the brand images; ships nothing but rendered pixels |
| Aileron Regular font (Sora Sagano) | Text in `assets/brand/` images; headings on the docs site (`docs/site/assets/fonts/aileron-regular.ttf`, the cut Pillow bundles) | CC0 1.0 | Public-domain dedication, so no licence conditions apply |
| MkDocs, Material for MkDocs, pymdown-extensions and their dependencies | Docs site build only (`tools/docs-site/requirements.txt`, A-12); not installed by `make setup` | BSD-2-Clause (MkDocs), MIT (Material, pymdown-extensions) | Build tools; the site ships Material's theme files (MIT) |
