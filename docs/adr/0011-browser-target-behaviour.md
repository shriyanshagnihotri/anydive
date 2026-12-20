# ADR-0011: Browser target geometry, capture and page-initiated behaviour

- Status: accepted
- Date: 2026-12-20
- Agent: A-4
- Related: C-2, C-3, C-4, D-2, D-7, D-11, DR-6, ADR-0002, ADR-0007

## Context
The browser target (A-4) drives Chromium over the DevTools protocol. C-4 leaves open how a tab
maps to a display, how capture keeps the core's freshness check working, and what happens when
the page itself opens dialogs, downloads or new tabs. The brain, the bench (A-9) and the
container image depend on these answers.

## Decision
- **Library.** `github.com/chromedp/chromedp` with `github.com/chromedp/cdproto` (both MIT, D-2).
  Protocol calls go straight to the tab session with `cdp.Call`; no chromedp query helpers.
- **Display.** One tab is the display, id `tab`. The viewport is fixed by
  `Emulation.setDeviceMetricsOverride` (default 1280 x 800, options `width`/`height`) with device
  scale factor 1, so frame pixels, display points and CSS pixels are the same numbers (D-7), on
  Retina laptops too. `Describe` reports scale 1.
- **Profile.** Launch mode uses a fresh temporary profile removed on `Close` (or `user-data-dir`).
  Attach mode (`attach=<DevTools URL>`) opens its own tab in a new browser context, so cookies and
  storage stay isolated from the user's tabs.
- **Capture.** Polled `Page.captureScreenshot` at `min(max_fps, 15)` (4 when unset), PNG by default
  (`capture-format=jpeg` is faster). Identical frames are delivered too (ADR-0007: idle capture
  must not look stalled). A screenshot that takes over 2 s (page blocked) yields no frame, so the
  core sees stalled capture rather than a stale image.
- **Input.** `Input.dispatchMouseEvent` and `Input.dispatchKeyEvent`. Key names are W3C `key`
  values plus `cmd`, `ctrl`, `alt`, `shift` and common aliases. Text is typed per character
  (keydown with text, keyup) so pages see real key events. On macOS, `cmd` + a/c/x/v/z also send
  the matching editing command, because Chromium handles those shortcuts in the native menu
  layer that DevTools input bypasses. Moves are animated (100 ms) only when the session is
  interactive and headed. `wait` and `stop` are implemented but the core performs them itself.
- **launch.** `url`: only `http`, `https`, `about:blank` (and `file` with `allow-file=true`); other
  schemes fail with `target_error`. `launch` returns after the page's load event, waiting at most 10 s (a
  slower page still succeeds, with `page still loading` in the detail), so the next command sees
  the new page. The tab outlives a session, so a new session's first frame shows whatever the
  previous one left. The core therefore sends a `launch` result only after a frame captured
  after the launch finished (or a capture equal to the last sent frame), waiting at most 3 s:
  the latest frame then has `captured_at_us >= finished_us`. The brain's client drops cached
  frames from before a successful launch, keeping the newest. Domain allowlisting stays in the core (ADR-0002 check 6). A
  navigation error (unknown host, refused) still shows Chromium's error page and is reported in
  the result detail with status `succeeded`: the input was delivered (C-3); the oracle judges the
  page. `app`: the browser is the only app and is already in front, so it succeeds with a detail
  saying so (after the core's allowlist check).
- **Readback.** `dom`: page script over the live DOM, trimmed to elements with a role (explicit or
  implicit) or own text; names from aria-label, aria-labelledby, labels, alt, content, placeholder
  or title; values; states (`focused`, `disabled`, `checked`, `selected`, `required`, `readonly`,
  `expanded`, `busy`, `invalid`, `secure`, `offscreen`); bounds from `getBoundingClientRect`;
  `ref` a unique CSS selector; `attributes` `tag`, `id`, `name`, `type`, `href`, and for form
  controls `form_action`/`form_method` (plus `formaction`/`formmethod` overrides on submit
  buttons), resolved by the DOM (RFC 0008). Page scripts run in an isolated world and read forms
  through their prototypes, so page JavaScript and named form controls cannot change what is
  reported. Without a region
  the whole document is walked (off-viewport nodes carry `offscreen`). A query returns each
  matching node with its subtree. `accessibility`: `Accessibility.getFullAXTree`, ignored and
  generic nodes collapsed, bounds from `DOM.getBoxModel`, `ref` `backend:<id>`. `text`: visible
  text nodes intersecting the viewport (or region), one line per visual line. `still`: PNG of the
  region. **Password inputs** carry state `secure` and their value is never read in `dom` or
  `accessibility`. Every readback carries `url` (RFC 0004): the top-level frame's URL and
  fragment from `Page.getFrameTree`, user name and password dropped.
- **Page-initiated behaviour.** Dialogs: `alert` and `beforeunload` accepted, `confirm` and
  `prompt` dismissed. Downloads denied unless `download-dir` is set. A new page in the target's
  browser context (window.open, `target=_blank`) is closed and its URL opened in the display tab
  (same scheme check); a popup that stays blank for 3 s is just closed. Each event is noted in the
  `detail` of the next command result.
- **Human input** (headed only, option `human-input`, default on when headed): a document script
  reports trusted `mousedown`, `wheel` and `keydown` through a `Runtime` binding. Events during a
  `Do` and 300 ms after it are ours and ignored. Escape twice within 1 s is `stop_key`.

## Consequences
The planner sees a browser exactly as a 1280 x 800 screen. Pages that rely on popups (OAuth
windows) behave as single-tab navigations. Changing the dialog or popup policy is a change to
this ADR. Coverage of iframes in `dom` readback is a later addition.
