---
title: AnyDive
hide:
  - navigation
  - toc
---

<!-- Landing page of the docs site (A-12). Sections marked anydive:include are pulled from the README at
build time by tools/docs-site/hooks.py, so the quick starts have one source. Links here are relative to
this file's place in the repo, docs/site/. -->

<div class="ad-hero" markdown>
<div class="ad-hero__text" markdown>
<p class="ad-eyebrow">Open-source computer-use agent · pre-release</p>

# Operate desktop and browser apps from a text instruction

AnyDive drives macOS apps and a Chromium browser the way a person would. It plans several actions per
model turn, checks each result by reading the screen back instead of trusting the model, and records a
trace of every run. The safety gate is local code, not a prompt.

[Quick start](#quick-start-browser){ .md-button .md-button--primary }
[How it works](../architecture.md){ .md-button }
[Source on GitHub](https://github.com/test-zeus-ai/anydive){ .md-button }
</div>
<div class="ad-hero__art" markdown>
![AnyDive mascot: a blue and white robot diver swimming out of an app window, app icons around it](../../assets/brand/mascot.png){ width="440" height="440" }
</div>
</div>

## In 30 seconds

<!-- anydive:include ../../README.md#_intro -->

No screen recording of a run is published yet; the transcript above is the output of the browser quick
start below, against the test page that ships with the repo.

## What it does

<div class="grid cards" markdown>

-   **Plans in bursts**

    ---

    One model turn plans several actions. A fast planner handles routine steps and hands doubtful ones
    to Claude.

    [Architecture](../architecture.md#planners)

-   **Checks by reading back**

    ---

    The DOM, page text, URL and the accessibility tree confirm each action, rather than the model's own
    say-so.

    [Readback oracles](../adr/0012-readback-oracles.md)

-   **Safety is local code**

    ---

    Policy files, human approvals, capture exclusions and a red-team suite. Screen text can never
    approve an action.

    [Policy and safety](../policy.md)

-   **Every run is traced**

    ---

    Each run is stored in SQLite, with optional frame recording, a redacted export and a one-page HTML
    report.

    [Traces](../traces.md)

-   **Voice on the Mac**

    ---

    Hold right ⌥ to talk, with on-device transcription, or press ⌥Space to type an instruction.

    [Voice](../targets/macos.md#voice-adr-0014)

-   **CLI, MCP and Claude Code**

    ---

    One `anydive` command, an MCP server with six tools, and a Claude Code plugin, all on the same run
    loop.

    [MCP and the plugin](../../plugin/README.md)

</div>

## Status

<!-- anydive:include ../../README.md#status -->

## See it run

<!-- anydive:include ../../README.md#see-it-run -->

## Install

<!-- anydive:include ../../README.md#install -->

## Quick start: browser

<!-- anydive:include ../../README.md#quick-start-browser -->

## Quick start: macOS

<!-- anydive:include ../../README.md#quick-start-macos -->

## Safety

<!-- anydive:include ../../README.md#safety -->

## Where next

| If you want to | Read |
| --- | --- |
| See how the parts fit together | [Architecture](../architecture.md) and [Contracts](../contracts.md) |
| Look up a command or option | [CLI reference](../cli.md) and [Configuration](../configuration.md) |
| Call AnyDive from another agent | [MCP call example](../../examples/mcp-call/README.md) and the [Claude Code plugin](../../plugin/README.md) |
| Check the measured results | [Gate G-1](../gates/g1.md) and [Bench](../bench.md) |
| Follow a design decision | [Decision records](records.md) |
| Contribute | [Contributor guide](../contributing.md) and [Security policy](../../SECURITY.md) |

!!! note "Disclaimer"

    <!-- anydive:include ../../README.md#disclaimer -->
