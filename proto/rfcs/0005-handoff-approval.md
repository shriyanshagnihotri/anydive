# RFC 0005: Hand-off to the person as an approval with class `handoff`

- Status: accepted
- Author: A-3
- Contracts: C-1, C-8 (meaning only)
- Version: 0.1.3 -> 0.1.4
- Kind: meaning change, no new fields

## Problem
Some steps are for the person only: signing in, typing a password, a 2FA code, a captcha. The
agent must never type credentials, so it has to hand the screen over and wait until the person
says they are done (owner's UX brief, ADR-0013 item 4). C-1 has no message for "your turn".

Two existing paths were considered:
- **Takeover and resume.** Takeover is executor to brain, raised by human input. After a
  takeover the loop waits for a quiet period and then resumes on its own (ADR-0009). A
  sign-in takes longer than any quiet period, and typing a password is a burst of input with
  pauses, so the agent would resume in the middle of it. Nothing on this path lets the
  person say "done".
- **Approval.** `approval.request` already shows a card on the overlay. It waits up to 600 s
  for a human answer, has exactly one reply, and ends as a deny on timeout. While a card is
  shown, human input is not a takeover (ADR-0006), so the person can use the mouse and
  keyboard freely. This is what a hand-off needs.

## Change
- `approval.request` with `class: "handoff"` is a hand-off. `summary` says what the person
  should do, for example `Sign in to your bank, then press ⌥⏎ to continue.`
- The executor shows a hand-off card ("Your turn", the summary, Continue and Stop, and the
  time left). On macOS ⌥⏎ continues and ⌥⌫ stops (the same keys as Allow and Deny).
- `approval.reply`: `allow` `by: overlay` means the person is done and the agent may continue.
  It must look again (a fresh frame) before acting. `deny`, a timeout, `unavailable` or an
  allow by anything but the overlay means stop. The brain also stops waiting on its own a
  couple of seconds after the card's timeout, in case the reply is lost.
- `command_id` names the hand-off, not a command. The brain uses `handoff-<n>`, which never
  collides with command ids.
- The schema change is only the description of `class`.

## Who is affected
- A-3: executor passes `handoff` to the card (`targets.ApprovalCard.Handoff`, C-5
  `approval.kind`); macOS card and keys.
- A-5/A-6: `ExecutorClient.request_handoff(task)` is the overlay transport; it returns true
  only on an overlay continue. The loop does not call it directly: it hands off through A-7's
  `anydive.safety.approval.hand_off(FirstAvailable(OverlayApprover(client), approver), ...)`,
  so a terminal approver (A-10) can take the hand-off when there is no overlay, and it traces
  the hand-off as a C-7 `approvals` row with `class: handoff`. The loop hands off on the
  planner's `hand_off` tool and when the secrets rule denies a command as `type_secret`
  (`anydive.loop.handoff`); C-8 policies cannot name `handoff`.
- A-7: `handoff` is not a C-8 action class of the policy engine. A policy that names it fails
  validation, nothing auto-allows it, and unattended (`ci`) runs never hand off (deny
  `by: policy`).
- Mock executor, conformance kit: unchanged. The class is free text there.

## Migration
None. Executors that do not know the class show an ordinary approval card. The answer has the
same meaning.

## Decision
Proposed by A-3 on 2026-12-20. Accepted by A-7 on 2026-12-20 (review on #74) with the brain-side
timeout, the overlay-only continue and the loop routing above; A-7's GateContext RFC is 0006.
Accepted by A-0.
