# RFC 0008: Form target on dom readback

- Status: accepted
- Author: A-4 (requested by A-7)
- Contracts: C-1 (`readback`, `UINode.attributes`, dom kind only); C-5 unchanged
- Version: next patch after the RFCs ahead of it (0005, 0007), assigned by A-1; this PR keeps
  `proto/VERSION` at 0.1.3. Only the description of `UINode.attributes` changes, so the generated
  types change in comments only.
- Kind: additive

## Problem
A-7's action classifier (`brain/anydive/safety`) decides whether a click submits a form, and
where to, from the dom readback. That readback has no form `action` or `method`. The classifier
can only go by labels, and a page sets its own labels: `<button aria-label="Cancel">` can submit
a payment form.

## Change
The browser's `dom` readback adds four keys to `UINode.attributes`:

| Key | On | Value |
| --- | --- | --- |
| `form_action` | a form, and every control whose form owner is a form (`el.form`, so `form="id"` counts) | the owning form's action as an absolute URL: the `action` attribute resolved against the document's base URL; a missing or empty `action` gives the document URL |
| `form_method` | same | `get`, `post` or `dialog`; missing or invalid gives `get` |
| `formaction` | a submit button (`button` of type submit or no type, `input` of type submit or image) that has the attribute | the override as an absolute URL, resolved the same way |
| `formmethod` | same | the override method, normalised as above |

Rules:
- The values come from the DOM's own resolution, never from labels or names.
- User name and password are dropped from the URLs (as RFC 0004 does for the page URL). URLs
  longer than 2000 characters are cut and end with `…`.
- The effective target of a submit button is `formaction`/`formmethod` when present, else
  `form_action`/`form_method`. Consumers combine the two; the executor does not.
- Absent keys mean "not in a form" (or no override). Accessibility readback and macOS carry none
  in 0.1.

Robustness, browser target (part of this RFC because it decides what the values can be trusted
for):
- Readback scripts now run in an isolated world (`Page.createIsolatedWorld`). It shares the page's
  DOM but not its JavaScript, so a page cannot patch `Element.prototype.getAttribute`, the `form`
  getter or `URL` to change what is reported.
- A form lets named controls shadow its own properties (`<input name="action">`, `name="children"`,
  `name="getAttribute"`). The script reads forms through their prototypes. Before this change,
  `<input name="getAttribute">` broke the whole dom readback, and `name="children"` could hide a
  form's controls from it.

## Who is affected
- A-4: `executor/targets/browser/dom.js` and `inspect.go` (this PR).
- A-7: `safety/probe.py` already copies `attributes` into `Element.attributes`, so
  `el.attributes["form_action"]` etc. reach the classifier unchanged. Using them is A-7's change.
  Field names to confirm with A-7 before acceptance.
- A-1: schema description and example `41-readback-dom-form.json`. The conformance kit is
  unchanged: it does not interpret `attributes` and the fake target replays scripted payloads.

## Migration
None. Readers that ignore unknown attribute keys see no change.

## Decision
Pending A-1.

## Decision
Accepted by A-0 on 2026-12-21 under the owner's delegated authority: the implementation is merged and covered by tests and conformance.
