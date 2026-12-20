# Add a provider or a target

AnyDive has two main extension points: model providers on the brain side, and targets on the executor
side. Both sit behind versioned contracts (C-6 and C-4), so a new one changes no loop or session code.

## Add a model

Most new models need no code. Every model AnyDive can use has an entry in the model registry,
[`brain/anydive/providers/models.toml`](../brain/anydive/providers/models.toml): its `provider:model`
reference, family, which API it speaks, whether it takes images and tool calls, its coordinate
convention and its prices. To add a model served by OpenRouter or an enabled OpenAI model, add an
entry to `$ANYDIVE_HOME/models.toml` (same format; an entry with the same `ref` replaces the packaged
one):

```toml
[[model]]
ref = "openrouter:vendor/some-model"
family = "vendor"
api = "chat"
image = true
tool_calls = true
parallel_tools = true
coords = "pixels"        # or "norm1000"; measure it, do not guess
price_in = 0.20
price_out = 0.80
price_cached = 0.02
verified = "2026-12-20"
```

Then use it per role in `anydive.toml` (see [Configuration](configuration.md#model-references)), or
for one run with `anydive run --model openrouter:vendor/some-model`. `anydive doctor` checks the roles
against the registry and the keys in the environment.

`coords` matters: some models answer in pixels of the image they were sent, others in 0 to 1000 of
each axis. [ADR-0015](adr/0015-non-claude-planners-judge-router.md) explains how it was measured for
the models in the registry. Run the bench before relying on a new model (see [Bench](bench.md)).

## Add a provider

A provider is a new vendor API, not just a new model. It implements the C-6 `Provider` protocol in
[`brain/anydive/interfaces/protocols.py`](../brain/anydive/interfaces/protocols.py): one method,
`stream(request)`, that sends a `ModelRequest` and yields normalised `ModelEvent`s (text, complete tool
calls, token counts, errors). The existing ones are the Anthropic provider
([`planner/anthropic.py`](../brain/anydive/planner/anthropic.py)) and the OpenAI-compatible one used
for OpenRouter and OpenAI ([`providers/openrouter.py`](../brain/anydive/providers/openrouter.py)).

Wiring a new provider touches code with three owners, so it goes through them:

1. The provider class and its branch in `make_provider` in
   [`brain/anydive/providers/__init__.py`](../brain/anydive/providers/__init__.py), with registry
   entries (the providers owner, A-6).
2. Its name in `KNOWN_PROVIDERS` and its key's environment variable in
   [`brain/anydive/config.py`](../brain/anydive/config.py) (A-0). Keys come only from the
   environment (D-12).
3. The variable added to contract C-9 through an RFC (see [Contracts](contracts.md)).

Every non-Anthropic planner runs through the generic planner
([`planner/generic.py`](../brain/anydive/planner/generic.py)), so a provider that streams tool calls
works as a planner, fast planner, executor model or judge without further changes. Record fixtures of
real responses for its unit tests; tests that call a real provider are marked `live` and never run in
CI.

## Add a target

A target adapts one kind of device to the executor. It implements the Go `Target` interface in
[`executor/targets/target.go`](../executor/targets/target.go) (contract C-4):

| Method | Does |
| --- | --- |
| `Describe` | Displays, supported commands and readback kinds, overlay and human-input support |
| `StartCapture` | Sends frames; excluded apps and windows must never appear in them |
| `Do` | Performs one C-2 command |
| `Inspect` | Answers a readback request (`dom`, `text`, `accessibility`, `still`) |
| `HumanInput` | Reports a person using the device, for takeover |
| `Overlay` | Shows labels, strokes and cards, if the target has an overlay |
| `ReleaseAll` | Releases every held key and button |
| `Close` | Frees everything |

Optional interfaces cover the rest ([ADR-0007](adr/0007-target-optional-interfaces.md)). The executor
core owns ordering, freshness, deadlines and takeover, so a target only performs and reports.

1. Put the target in `executor/targets/<name>/`, and any native helper in `shims/<name>/`. The
   [fake target](../executor/targets/fake) is the smallest complete example; the
   [browser target](targets/browser.md) is a real one written in Go only, and the
   [macOS target](targets/macos.md) one with a native helper.
2. Register it by name in an `init` function with `targets.Register`, and add one blank import to
   [`executor/cmd/anydive-executor/targets.go`](../executor/cmd/anydive-executor/targets.go). Then
   `anydive-executor --target <name>` runs it, and `--target-opt key=value` passes its options.
3. Pass the [conformance kit](../tests/conformance/README.md). A target is accepted only when it passes
   the full kit.

The brain needs no change for a new target beyond the name it is started with; `anydive run --target`
lists the targets the CLI knows today (`macos`, `browser`). Windows, Linux, Android and iOS targets are
planned after version 0.1.
