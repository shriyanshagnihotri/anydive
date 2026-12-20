# Provenance and clean-room statement

This page says what AnyDive is built from and what it deliberately does not use. It follows decision D-1
and the legal position in the design reference ([DR-8](handover/design-reference.md#dr-8-safety-controls-data-handling-and-legal-position)).

## What AnyDive is

AnyDive is an independent open-source project. It is not affiliated with, endorsed by or compatible with
OpenAI or its Skydive product. Compatibility with Skydive, its endpoint, its accounts or its wire format is
an explicit non-goal ([handover](handover/handover.md#mission-scope-and-non-goals)).

## What it is built from

- **Public descriptions.** Product announcements, help pages, a published system card, press coverage and
  public papers on computer-use and action models. The full list, with how each source was used, is in
  [Findings and sources](handover/findings-and-sources.md#sources).
- **Observation of metadata on the owner's own machine.** Process lists and network timing, used to set
  latency and bandwidth targets (findings F-1 to F-3). The raw captures are not in this repo and never
  will be.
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
  in our own format ([F-5](handover/findings-and-sources.md#f-5-third-party-teardowns)).
- **Third-party code** only under MIT, BSD or Apache 2.0 licences (D-2), each listed in
  [`THIRD_PARTY.md`](../THIRD_PARTY.md): the official Anthropic SDK, an HTTP client, a WebSocket
  library and PyYAML on the Python side; a WebSocket library and the chromedp DevTools client on the Go
  side. The macOS helper uses only Apple's system frameworks.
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

- No code, protocol notes or teardown write-ups from Skydive-protocol clients. The sources concerned are
  marked "Do not open (D-1)" in [Findings and sources](handover/findings-and-sources.md#sources).
- No call to any ChatGPT or Skydive endpoint, and no use of ChatGPT accounts, sessions or credentials.
- No copy of Skydive's wire format, event names or message layout.
- No code, data or credentials from any employer or customer.

OpenAI models can be used through OpenAI's public API as an optional provider, off by default (D-5). That
is an ordinary API integration and has nothing to do with Skydive.

## Why

OpenAI's terms restrict reverse engineering of its services. Building only from public material, keeping
our own protocol, and keeping private-protocol code out of every contributor's view keeps AnyDive clear of
that, and lets anyone audit the project's origins from this repo alone. Risk R-7 requires a legal opinion
before the repo is made public.

## Open before the repo goes public

- A legal opinion (R-7).
- The mascot's provenance and licence (owner).
- A check of `THIRD_PARTY.md` against the final dependency set of the release.

## Brand assets

The mascot and the images derived from it are described in
[`assets/brand/README.md`](../assets/brand/README.md). The mascot was provided by the owner. Where it was
made and the licence it is used under are **pending owner confirmation**, and must be recorded there
before the repo goes public. The derived images add only the palette and a CC0 font.

## For contributors

If you contribute, the same rule applies to you: do not read, paste or adapt code from Skydive-protocol
clients, and do not add any call to a ChatGPT endpoint. See [`CONTRIBUTING.md`](../CONTRIBUTING.md).
