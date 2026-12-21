<p align="center">
  <img src="assets/brand/header.png" alt="AnyDive: operate desktop and browser apps from a text instruction" width="800">
</p>

AnyDive is an open-source agent that operates macOS apps and a Chromium browser from a text or voice
instruction. It plans several actions per model turn, checks the result by reading the screen back
rather than trusting the model, and records a trace of every run.

```text
$ anydive run --target browser --start-url http://127.0.0.1:8765/form.html \
    --assert 'text_visible:Order confirmed' \
    "Order 3 Pro seats for Ana Lima, email ana.lima@example.test. Accept the terms and submit the order."
run on browser (Ctrl-C stops)
instruction r1 (api)
step   1  Clicking
step   2  Typing 8 characters
...
  approval needed: purchase: Clicking
  reason: purchase: the control is labelled 'Submit order submit' (submit order)
  Approve? [y/N] (30 s) y
  approved
step  11  Clicking
step  12  Finishing
check text_visible: pass

success: Order confirmed (ORD-9348): Ana Lima, 3 Pro seats, terms accepted; password field left blank.
run 20261220-230104-fcff2c: 5 steps, $0.0347, burst gap 3301 ms
```

Typed text is never printed, only its length. The submit click waited for a human yes because the
default policy treats it as a purchase. The `step` lines number the commands sent to the screen (12
here); the summary's `5 steps` counts planner turns, each of which can send several commands.

## See it run

A real run on the test form that ships with the repo: one sentence in, four model turns, 9.6 seconds,
five US cents. The frames are AnyDive's own captures of the page.

![AnyDive filling the test order form, then the confirmation page](assets/screenshots/browser-run.png)

Every run leaves a trace. `anydive trace export last --html` turns it into a one-page report: cost,
latency, a timeline of model calls and commands, and every step. The instruction is redacted by default.

![The HTML trace report for that run](assets/screenshots/trace-report.png)

`anydive bench` runs suites of tasks many times and reports the numbers the project is judged on. This
is the macOS run from 21 December 2026:

![Bench report for r1-macos: 9 of 10 runs passed, median gap 2787 ms](assets/screenshots/bench-report.png)

## Status

**Version 0.1.2, early release.** Interfaces, flags and defaults can still change before 1.0. AnyDive is
an independent, educational project; see the [provenance note](docs/provenance.md).

What works on `main`:

- **Browser target.** Headless (or headed) Chromium driven over the DevTools Protocol, with DOM, text
  and URL readback, including the form a control submits to.
- **macOS target.** A Swift helper for capture, input, accessibility readback and the stop key, on
  several displays; capture follows the window being acted on. An overlay shows the pointer, step
  captions, a pause pill when you take over, and approval and hand-off cards. Pointing marks can be
  drawn from a test harness; runs do not send them yet.
- **Voice and summon (macOS 26 or later).** Hold right ⌥ to talk, with on-device transcription, or press
  ⌥Space to type an instruction into a prompt.
- **Planners.** Claude by default. Optional: a fast planner (Qwen first, Claude on doubt), a fast
  executor model for named steps, verify-and-repair when the planner says it is done, success checks
  derived from the instruction, and a second-model judge.
- **Safety gate.** Policy files, approvals, capture exclusions, no typing of secrets, a model risk check
  and a red-team suite.
- **Traces.** Every run is stored in SQLite, with optional frame recording, a redacted export and a
  one-page HTML report.
- **Surfaces.** The `anydive` command (`doctor`, `executor`, `run`, `trace`, `bench`, `mcp serve`,
  `voice`), an MCP server and a Claude Code plugin.

Measured on the browser bench suite with the shipping configuration (fast planner, Claude as fallback):
gate G-2 ([report](docs/gates/g2.md)) passed with 219 of 220 runs succeeding and a median gap of 1364 ms
between action bursts; gate G-1 ([report](docs/gates/g1.md)) had 220 of 220 at 1717 ms. On macOS,
`textedit-hello-save` passed 10/10 with Claude and 10/10 with the fast planner. The longer `r1-macos`
task passes 9 or 10 of 10; with Claude planning without extended thinking its median gap is 2.8 s, so
R-1 (2.0 s) is not yet met on macOS ([details](docs/gates/g1.md#r-1-on-macos-r1-macos-live-after-010)). Drawing tasks (for example a landscape on excalidraw.com) use an
explore, compose and layered-draw phase ([ADR-0021](docs/adr/0021-drawing-phase-explore-compose-layers.md)).
Progress is on the [status board](docs/status/README.md).

## Install

One line, on macOS or Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/test-zeus-ai/anydive/main/install.sh | sh
```

It needs Git, Go and, on macOS, the Xcode command-line tools; it installs [uv](https://docs.astral.sh/uv/)
if you do not have it. It clones the latest release into `~/.anydive/src`, builds it, puts the
`anydive` command on your PATH and creates `~/.anydive/env`, readable only by you, for your API key.
If `ANTHROPIC_API_KEY` is set in your shell, it is saved there; it is never printed. Run the same line
again to update. [`install.sh`](install.sh) is short; read it first if you prefer. To pin a version:
`curl -fsSL … | ANYDIVE_REF=v0.1.2 sh`.

<details>
<summary>Install by hand instead</summary>

```sh
git clone https://github.com/test-zeus-ai/anydive.git
cd anydive
make build                          # bin/anydive-executor (and bin/anydive-shim on macOS)
uv tool install --editable ./brain  # puts `anydive` on your PATH
mkdir -p ~/.anydive && chmod 700 ~/.anydive
printf 'ANTHROPIC_API_KEY=...\n' > ~/.anydive/env && chmod 600 ~/.anydive/env
```

</details>

## Quick start: browser

This runs a task against a test page on your own machine, in a headless Chromium. You need Google
Chrome or Chromium, and an Anthropic API key in `~/.anydive/env` (see [Install](#install)). AnyDive
reads keys from the environment only, never from its config file, and never prints them.

1. Install AnyDive (above), then go to the checkout: `cd ~/.anydive/src`.
2. If the installer did not save your key, add it:

   ```sh
   printf 'ANTHROPIC_API_KEY=...\n' >> ~/.anydive/env
   ```

3. Check the machine, then start a headless browser executor in the background:

   ```sh
   anydive --env-file ~/.anydive/env doctor --target browser
   anydive executor start --target browser    # add --headed to watch the window
   ```

   Before the executor is started, `doctor` reports `fail executor`. No other line should say `fail`.

4. Serve the test pages that ship with the repo, in a second terminal:

   ```sh
   python3 -m http.server 8765 --bind 127.0.0.1 --directory bench/fixtures/web
   ```

5. Run a task:

   ```sh
   anydive --env-file ~/.anydive/env run --target browser --max-cost 0.50 \
     --start-url http://127.0.0.1:8765/form.html \
     --assert 'text_visible:Order confirmed' \
     "Order 3 Pro seats for Ana Lima, email ana.lima@example.test. Accept the terms and submit the order."
   ```

   When it asks `Approve? [y/N]` before submitting the order, type `y`. Any other answer, or no answer
   within the policy's `approval_timeout_s` (30 seconds by default), is a deny. Without a terminal
   (stdin not a TTY) every approval is denied; see `anydive run --help` for `--approve`. A successful run ends with `success:` and exit status 0. It costs a
   few US cents.

6. Look at what happened, and stop the executor when you are done:

   ```sh
   anydive trace show last
   anydive trace export last --html -o run.html
   anydive executor stop --target browser
   ```

## Quick start: macOS

The macOS target operates the apps on your desktop, so try it with stock apps and files you do not mind
changing. It needs macOS 14 or later, and macOS 26 or later for voice.

1. [Install](#install) AnyDive and add your key, then `cd ~/.anydive/src`.
2. Grant the permissions. macOS gives them to the app you run AnyDive from, such as your terminal, not
   to AnyDive itself:

   ```sh
   bin/anydive-shim --setup            # Accessibility, then Screen Recording
   bin/anydive-shim --setup --voice    # the same, plus Microphone for voice
   ```

   It opens the right System Settings pane and waits for each switch. Quit and reopen your terminal
   afterwards: macOS applies Screen Recording only after a restart. Every Mac setting, and fixes for
   a silent mic or clashing keys, are in [Setting up your Mac](docs/macos-setup.md).
3. Check the machine and start the executor:

   ```sh
   anydive --env-file ~/.anydive/env doctor --target macos
   anydive executor start --target macos
   ```

4. Run a task. The overlay shows the pointer and each step:

   ```sh
   anydive --env-file ~/.anydive/env run --target macos --max-cost 0.50 \
     "Open TextEdit, create a new document and type: Hello from AnyDive"
   ```

   Move the mouse or type to take over: the run pauses. Press Escape twice to stop it. Approvals appear
   as a card at the top of the screen: `⌥⏎` allows, `⌥⌫` denies.
5. Talk to it, or summon it (macOS 26 or later):

   ```sh
   anydive --env-file ~/.anydive/env voice
   ```

   Hold right ⌥, say a task and release. Hold it again during a run to correct it. Press ⌥Space to type
   an instruction instead. Audio is transcribed on the Mac and never leaves it.

More in [macOS target](docs/targets/macos.md).

## Safety

AnyDive moves a real mouse and keyboard, so safety is enforced by local code, not left to the model.

- A policy file decides which apps and sites a run may touch, which actions need a human yes (submitting
  a form, sending a message, deleting, paying, changing permissions, leaving the allowlist) and which are
  never allowed. A timeout is a deny. Unattended runs, including every MCP run, deny anything that needs
  a person unless the policy preapproves it.
- Text on the screen is treated as data. It can never change the policy or approve an action.
- The agent never types passwords, keys or tokens. On macOS, sign-in, 2FA and captchas are handed back
  to you with a card.
- Moving the mouse or typing pauses the agent. Escape twice stops it.
- Apps listed for exclusion, such as password managers, never appear in captured frames.
- Frames stay in memory unless you turn recording on. Trace exports are redacted by default.
- No telemetry, no accounts, no hosted service.

The rules and their limits are in [Policy and safety](docs/policy.md), and the threat model in
[Safety](docs/safety.md). Do not point AnyDive at real accounts, payment pages or production systems.

## Model support

Models are named as `provider:model`, per role, in `$ANYDIVE_HOME/anydive.toml`. With only
`ANTHROPIC_API_KEY` set, every role uses Claude. See [Configuration](docs/configuration.md).

| Provider | Models in the registry | Used for | Measured on the browser suite |
| --- | --- | --- | --- |
| Anthropic | `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-opus-5-5` | Planner (default), gate risk check, easy steps, judge | Sonnet alone: 89 % success over 44 runs, median burst gap 3121 ms |
| OpenRouter | `qwen/qwen4-35b-a3b`, `qwen/qwen3.8-flash`, `deepseek/deepseek-v4.1-flash-1214` and others | Fast planner and executor model; planner on its own | Qwen4 alone: 79 % over 66 runs, 1417 ms. With Claude as fallback: 220/220, 1717 ms |
| OpenRouter, Decisions API | `typesafe/jev-1.16` | Judge for checks the readback cannot decide | |
| OpenAI | `gpt-5.5` | Optional, disabled by default (D-5) | Not measured |

The first two measurements are from [ADR-0015](docs/adr/0015-non-claude-planners-judge-router.md), the
third from [G-1](docs/gates/g1.md). They are this project's own bench runs on synthetic pages, not a
comparison with any other product. Model names and prices change; the registry is
[`brain/anydive/providers/models.toml`](brain/anydive/providers/models.toml).

## Documentation

- [Architecture](docs/architecture.md): components and one run end to end.
- Targets: [browser](docs/targets/browser.md) and [macOS](docs/targets/macos.md).
- [Configuration](docs/configuration.md): environment variables and `anydive.toml`.
- [CLI reference](docs/cli.md): every command and option.
- [Policy and safety](docs/policy.md), and the [threat model](docs/safety.md).
- [Traces](docs/traces.md) and [Bench](docs/bench.md).
- [Add a provider or a target](docs/extending.md).
- [Contributor guide](docs/contributing.md) and [Contracts](docs/contracts.md).
- [Provenance](docs/provenance.md): what AnyDive is built from, and what it deliberately does not use.
- [Examples](examples/README.md): a web form, a desktop note, and an MCP call from another agent.
- [It feels the same. It does not feel special.](docs/essays/same-not-special.md): an essay on
  building this with agents.
- [All docs](docs/README.md).

## Provenance

AnyDive is an independent project, built from public material and its own protocol. It is not
affiliated with or compatible with OpenAI's Skydive, and no code from clients of Skydive's private
protocol is used. See [Provenance](docs/provenance.md).

## Disclaimer

AnyDive is an independent, educational open-source project. It is not affiliated with, endorsed by or
meant to compete with OpenAI, Skydive or any other product. Product names belong to their owners. It is
built clean-room from public descriptions; see [Provenance](docs/provenance.md).

## Licence

[Apache 2.0](LICENSE). Third-party components are listed in [`THIRD_PARTY.md`](THIRD_PARTY.md).
