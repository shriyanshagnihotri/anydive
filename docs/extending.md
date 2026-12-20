# Add a provider or a target

> **Pending.** The extension points exist as interfaces, but the first real implementations have not
> merged, so there is no worked example yet.

<!-- TODO(A-11): write the provider walkthrough from A-6 (brain/anydive/providers/) and the target
walkthrough from A-4 / A-3 (executor/targets/) once merged. -->

## Add a model provider

Model providers implement the `Provider` protocol in [`brain/anydive/interfaces/`](../brain/anydive/interfaces)
(contract C-6): one method that streams a model's response as normalised events, covering tool calls, token
counts and errors. A model is then referred to as `provider:model` in
[Configuration](configuration.md#model-references). Today the known providers are `anthropic`,
`openrouter` and `openai`.

## Add a target

A target adapts one kind of device to the executor. It implements the Go `Target` interface in
[`executor/targets/target.go`](../executor/targets/target.go) (contract C-4): describe capabilities, start
capture, perform one input, answer readback requests, report human input, draw the overlay, and release
all held input. A target registers itself by name, and must pass the full
[conformance kit](../tests/conformance/README.md) before it is accepted.

Windows, Linux, Android and iOS targets are planned after version 0.1.
