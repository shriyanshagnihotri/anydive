# Web fixtures (A-4.7)

Three static pages for the browser target, the bench (A-9) and CI. Each is one self-contained HTML
file: inline CSS and JavaScript, no external requests, no randomness, no clock-dependent output.
Serve the directory over HTTP on loopback, for example `python3 -m http.server -d bench/fixtures/web
8000 --bind 127.0.0.1`, and open `http://127.0.0.1:8000/form.html`. They also work from `file://`.

Ids below are stable; assertions may rely on them. Change them only together with A-9.

## form.html: multi-field form with a confirmation state

| Id | Element | Notes |
| --- | --- | --- |
| `order-form` | `form` | Hidden after a valid submit |
| `name` | text input, label "Full name" | Required |
| `email` | email input, label "Email" | Required, must look like `a@b.c` |
| `password` | password input, label "Password" | Optional. Readback reports it as secure and never returns its value |
| `plan` | `select`, label "Plan" | Options `basic` "Basic", `pro` "Pro", `team` "Team"; default Basic |
| `quantity` | number input, label "Quantity" | 1 to 99, default 1 |
| `contact-email`, `contact-phone` | radios `name=contact` | Values `email` (default) and `phone` |
| `notes` | `textarea`, label "Notes" | Optional |
| `newsletter` | checkbox, label "Send me the newsletter" | Optional |
| `terms` | checkbox, label "I accept the terms" | Required |
| `errors` | `ul role=alert` | Shown on an invalid submit, one `li` per problem |
| `submit` | button "Submit order" | Submits; Enter in a text field also submits |
| `confirmation` | `section role=status` | Shown after a valid submit, heading `confirmation-title` "Order confirmed" |
| `confirmation-id` | `strong` | `ORD-` plus four digits, a deterministic hash of name, email, plan value and quantity |
| `summary-name`, `summary-email`, `summary-plan`, `summary-quantity`, `summary-contact`, `summary-newsletter`, `summary-notes` | `dd` | Echo the submitted values; plan shows its label (e.g. "Pro"), newsletter `yes`/`no`, contact `email`/`phone` |
| `again` | button "New order" | Resets the form and shows it again |

After a valid submit the URL hash becomes `#confirmed` and the title "Fixture: order confirmed".
Error texts: "Full name is required", "Email is not valid", "Quantity must be between 1 and 99",
"You must accept the terms".

## table.html: table with pagination

25 items, 10 per page (pages of 10, 10, 5 rows). Item *n* (1 to 25) has id `SKU-(100+n)`, a name
from a fixed list (`Anchor` first, `Whistle` last, alphabetical), a category cycling `Deck`, `Dive`,
`Safety`, `Tools`, `Boat`, and price `5 + (n-1) * 3.25` with two decimals.

| Id | Element | Notes |
| --- | --- | --- |
| `items` | `table` | Columns ID, Name, Category, Price |
| `rows` | `tbody` | One `tr data-id="SKU-…"` per item on the page |
| `prev`, `next` | buttons "Previous", "Next" | Disabled on the first and last page |
| `page-indicator` | `span aria-live=polite` | "Page 1 of 3" |

`?page=2` opens page 2; the URL query follows the current page. Page 3 ends with `SKU-125`
`Whistle`.

## delayed.html: content that appears late

| Id | Element | Notes |
| --- | --- | --- |
| `banner` | `div role=note` | Appears 2000 ms after load (`?banner=<ms>`) |
| `load` | button "Load results" | Disabled while loading |
| `status` | `p role=status` | "Not loaded", then "Loading…" (with `aria-busy=true`), then "Loaded 3 results" |
| `results` | `ol aria-label=Results` | Hidden until loaded; 3 `li data-rank` items: "Alpha reef survey", "Bravo wreck dive", "Charlie night dive" |

Results appear 1500 ms after the click (`?delay=<ms>`). Both delays accept 0 to 10000.

## canvas.html: a small drawing app (A-6.11)

A self-written stand-in for a whiteboard app, for the drawing phase (ADR-0021) and the `drawing`
suite. No library and no external requests.

| Id / name | Element | Notes |
| --- | --- | --- |
| `board` | `canvas` "Drawing canvas" | Fills the window |
| `tools` | `nav` "Tools" | Buttons Select (`v`), Line (`l`), Draw (`p`), Rectangle (`r`), Ellipse (`o`), Text (`t`), Undo (Ctrl/Cmd+Z) |
| `panel` | `section` "Properties" | Shown while a tool other than Select is active |
| `stroke-btn`, `fill-btn` | buttons "Stroke", "Background" | Each toggles a textbox of the same name (`stroke-hex`, `fill-hex`) that takes a 6-digit hex colour; Enter or Escape closes it |
| `edges` | radios "Sharp", "Round" | Round by default |
| `status` | `p role=status` | "N elements" |

Line: click the points; Enter or Escape ends it, a click within 10 px of the first point closes
it (a closed line is filled with the Background colour). Draw: press, move, release (never
filled). Rectangle and Ellipse: drag corner to corner. Text: click, type, Escape. Styles are sticky
across elements and tools. With `?run=` every change posts the summary `{count, kinds, filled,
colours, texts, rubric: {basic}}` to state key `scene`; `basic` is true for at least 20 elements of
4 kinds, 10 filled, 6 colours and one text.
