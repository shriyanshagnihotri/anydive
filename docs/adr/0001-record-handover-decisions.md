# ADR-0001: Adopt the handover decisions D-1 to D-15

- Status: accepted
- Date: 2026-12-20
- Agent: A-0
- Related: D-1 to D-15

## Context
The build is planned in the build handover, then in the repo. Decisions D-1 to D-15 there are fixed for
version 0.1. (On 2026-12-21 the handover was removed from the public tree and is kept privately; the
decisions are summarised in [Project plan and decisions](../project.md).)
The repository started with an MIT `LICENSE` from GitHub's repo template, which conflicted with D-2.

## Decision
- The repo copy of the handover is authoritative from this commit on.
- Licence is Apache 2.0 (D-2). The MIT file is replaced, `NOTICE` and `THIRD_PARTY.md` are added.
- Git flow follows the handover working agreement: `agent/a<n>-<topic>` branches, one pull request per
  deliverable into `main`, merged by A-0 when CI is green.
- Python is managed with `uv`, requires Python 3.12 or newer, and is checked with `ruff` and `mypy --strict`.
- Go is a single module at `executor/` (`github.com/shriyanshagnihotri/anydive/executor`).
- Swift is a single package at `shims/macos/` with the executable `anydive-shim`.
- The C-9 config loader also accepts `OPENAI_API_KEY` for the optional, off-by-default OpenAI provider (D-5).
  This is an additive extension of C-9.

## Consequences
All agents branch from `main` and build with `make setup lint test`.
