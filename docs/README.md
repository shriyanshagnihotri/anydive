# AnyDive documentation

AnyDive is pre-release. Start with the [README](../README.md) and its quick starts.

| Page | What it covers |
| --- | --- |
| [Architecture](architecture.md) | Components, planners, one run end to end, where things run |
| [Browser target](targets/browser.md) | Chromium over DevTools, options, readback, the container image |
| [Setting up your Mac](macos-setup.md) | Every macOS setting for the `macos` target: permissions, restart, microphone, keys, multiple displays |
| [macOS target](targets/macos.md) | Permissions, the helper, overlay, voice, running unsigned in development |
| [Configuration](configuration.md) | Environment variables, `anydive.toml` and the model registry (C-9) |
| [CLI reference](cli.md) | Every `anydive` command and option, generated from `--help` |
| [Policy and safety](policy.md) | Policy files, approvals, hand-offs, stop and takeover |
| [Safety](safety.md) | Threat model, the gate's fixed rules, the red-team suite |
| [Traces](traces.md) | What a run records, and how to read and export it |
| [Bench](bench.md) | Running the suite, reading a report, results so far |
| [Add a provider or a target](extending.md) | Models, providers and targets |
| [Contracts](contracts.md) | The eleven contracts, `proto/`, and how to change them |
| [Contributor guide](contributing.md) | Setup with `make`, path ownership, pull requests, contract RFCs |
| [Provenance](provenance.md) | What AnyDive is built from and what it does not use |
| [It feels the same. It does not feel special.](essays/same-not-special.md) | An essay on building AnyDive with agents |
| [Project plan and decisions](project.md) | Decisions (D-n), risks and stop criteria (R-n), gates (G-n) |

The same pages are published as a docs site, built with `make docs-site` (see
[Documentation](contributing.md#documentation) in the contributor guide).

Background, for contributors: [Project plan and decisions](project.md) (decisions D-n, risks R-n and
gates G-n), the [decision records](adr/0001-record-handover-decisions.md), the
[gate reports](gates/g1.md) and the [status board](status/README.md).
