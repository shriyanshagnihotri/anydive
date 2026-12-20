# Provenance and clean-room statement

This page says what AnyDive is built from and what it deliberately does not use. It follows decision D-1
([Project plan and decisions](project.md#decisions)).

AnyDive was built by several agents working from an internal build handover. That handover, with its
design notes and research findings, is kept privately and is not published; the decisions, risks and
gates that the public docs rely on are summarised in [Project plan and decisions](project.md).

## What AnyDive is

AnyDive is an independent, educational open-source project. It is not affiliated with, endorsed by or
meant to compete with OpenAI, Skydive or any other product. Product names belong to their owners. It is
built clean-room from public descriptions (this page).

It is not compatible with OpenAI's Skydive product either. Compatibility with Skydive, its endpoint, its
accounts or its wire format is an explicit non-goal (D-1).

## What it is built from

- **Public descriptions.** Product announcements, help pages, a published system card, press coverage and
  public papers on computer-use and action models. The list of sources, with how each was used, is part
  of the private build handover.
- **Observation of metadata on the owner's own machine.** Process lists and network timing, used to set
  latency and bandwidth targets. The raw captures are not in this repo and never will be.
- **Published vendor documentation** for the APIs AnyDive calls: Anthropic's Messages API and computer
  use tool, OpenRouter's OpenAI-compatible chat API and its Decisions API (used by the judge), and,
  optionally and off by default, OpenAI's public API.
- **Public platform interfaces** for the targets: Apple's ScreenCaptureKit, Quartz event services,
  accessibility API and on-device speech transcription for the macOS helper, and the Chrome DevTools
  Protocol for the browser target, each from its public documentation.
- **Our own protocol.** The wire protocol between brain and executor (contract C-1), the command set (C-2),
  the result codes (C-3) and the trace schema (C-7) were designed for this project and are defined in
  [`proto/`](../proto/README.md). A few general ideas from public descriptions are used as ideas only:
  stamping commands with the frame they were based on, marking commands ready before they run, returning
  results in order, and releasing held keys when a person takes over. They appear under our own names and
  in our own format.
- **Third-party code** under MIT, BSD or Apache 2.0 licences (D-2), each listed in
  [`THIRD_PARTY.md`](../THIRD_PARTY.md): the official Anthropic SDK, an HTTP client, a WebSocket
  library, PyYAML, jsonschema and pydantic on the Python side; a WebSocket library and the chromedp
  DevTools client on the Go side. The macOS helper uses only Apple's system frameworks. One
  transitive Python dependency, typing-extensions (via pydantic and the Anthropic SDK), is under the
  PSF-2.0 licence, which D-2 does not list; A-0 accepted it on 2026-12-21: PSF-2.0 is permissive,
  OSI-approved and compatible with Apache 2.0, and the package is a transitive dependency, not vendored.
- **Build tools and a font**, not part of AnyDive itself: Pillow (HPND) renders the brand images in
  `assets/brand/`, MkDocs and Material for MkDocs (BSD and MIT) build the docs site, and the Aileron
  font (CC0 1.0) is used in the brand images and the site's headings.
- **Our own test material.** The web pages in `bench/fixtures/web/`, the bench tasks and the red-team
  cases in `tests/redteam/` were written for this project and hold only synthetic data. No real screen
  content is in the repo (R-8): images are allowed only under `assets/` and `bench/fixtures/`, and
  `make lint` checks this.
- **Our own measurements.** Every speed, success or cost figure in these docs comes from this
  project's bench on those synthetic pages ([Bench](bench.md)). The docs make no numeric comparison
  with other products.

## What it deliberately does not use

Under D-1, nobody building AnyDive reads, fetches or copies code from clients that implement OpenAI's
private Skydive protocol. Concretely:

- No code, protocol notes or teardown write-ups from Skydive-protocol clients. The private source list
  marks the sources concerned "Do not open (D-1)" for every build agent.
- No call to any ChatGPT or Skydive endpoint, and no use of ChatGPT accounts, sessions or credentials.
- No copy of Skydive's wire format, event names or message layout.
- No code, data or credentials from any employer or customer.

OpenAI models can be used through OpenAI's public API as an optional provider, off by default (D-5). That
is an ordinary API integration and has nothing to do with Skydive.

## Why

OpenAI's terms restrict reverse engineering of its services. Building only from public material, keeping
our own protocol, and keeping private-protocol code out of every contributor's view keeps AnyDive clear of
that. This page and the repo's history are the public record of how it was built.

## Decision on R-7 (2026-12-21)

Risk R-7 (similarity to Skydive draws a complaint) called for a legal opinion before the repo is made
public. On 2026-12-21 the owner chose instead to publish AnyDive as an educational project with the
disclaimer above, shown in the README, on the docs site and on this page. No formal legal opinion was
obtained.

## Release check

`THIRD_PARTY.md` was checked against the direct dependencies of release 0.1.0 (`brain/pyproject.toml`,
`executor/go.mod`) on 2026-12-21.

## Brand assets

The mascot and the images derived from it are described in
[`assets/brand/README.md`](../assets/brand/README.md). The mascot was AI-generated for the owner, who
released it with the project under Apache 2.0, the same licence as the repo (confirmed 2026-12-21). The
derived images add only the palette and a CC0 font.

## For contributors

If you contribute, the same rule applies to you: do not read, paste or adapt code from Skydive-protocol
clients, and do not add any call to a ChatGPT endpoint. See [`CONTRIBUTING.md`](../CONTRIBUTING.md).
