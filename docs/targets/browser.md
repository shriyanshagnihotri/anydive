# Browser target

> **Pending.** This page will be written when the browser target merges.

<!-- TODO(A-11): fill from A-4 (executor/targets/browser/, docker/executor-browser/) once merged. -->

The browser target will drive a headless Chromium through the Chrome DevTools Protocol: screen capture,
mouse and keyboard input, and DOM readback for verification. It will ship as a container image with the
executor and the browser inside, so a run needs no access to your desktop.

Planned contents of this page:

- Building and starting the container.
- Connecting the brain to it over TLS with `ANYDIVE_EXECUTOR_TOKEN` (see [Configuration](../configuration.md)).
- Which commands and readback kinds the target supports.
- Domain allowlists for headless runs.

The macOS target's page (`docs/targets/macos.md`) is drafted by the macOS target work and will be linked
here when it lands.
