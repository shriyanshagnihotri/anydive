# Examples

| Example | Target | Runs unattended | What it shows |
| --- | --- | --- | --- |
| [web-form](web-form/README.md) | Browser, headless | Yes | Fill and submit a form, checked by readback, under a narrow policy |
| [desktop-note](desktop-note/README.md) | macOS | No, you watch it | Write and save a note in TextEdit, with the overlay, approvals and takeover |
| [mcp-call](mcp-call/README.md) | Browser, headless | Yes | Another program calls AnyDive as an MCP tool |

All of them need the setup from the [browser quick start](../README.md#quick-start-browser): `make
build`, `uv tool install --editable ./brain`, and `ANTHROPIC_API_KEY` in `~/.anydive/env`. They use
only the synthetic pages in `bench/fixtures/web/` or a new TextEdit document; never point an example at
a real account or site.
