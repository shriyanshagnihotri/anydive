# Policy and safety

> **Pending.** The safety gate has not merged yet. The placeholder gate in the brain interfaces
> (`AllowAllGate`) allows every command, so do not point AnyDive at anything you care about.

<!-- TODO(A-11): fill from A-7 (brain/anydive/safety/, policy/, tests/redteam/) once merged, and link
the threat model in docs/safety.md, which A-7 drafts. -->

Safety in AnyDive is enforced by local code, not left to the model (D-9). The design, from contract C-8
and the [design reference](handover/design-reference.md#dr-8-safety-controls-data-handling-and-legal-position):

- A **policy file** (YAML) lists the apps and domains a run may touch, apps excluded from capture, actions
  that need a human yes, actions that are never allowed, and step, time and cost budgets.
- **Approvals.** Actions such as submitting a form, sending a message, deleting, paying or changing
  permissions wait for a human to approve. A timeout counts as a deny.
- **Screen content is data.** Text seen on screen can never change the policy or grant an approval.
- **Capture exclusions** keep excluded apps out of every frame, so their content never leaves the machine.
- **Stop key and takeover.** Touching the mouse or keyboard pauses the agent; the stop key ends the run.
- **No secrets typed.** The agent never types passwords or keys.

The policy file is chosen with `ANYDIVE_POLICY` or `[policy] path` (see [Configuration](configuration.md)).
Its format and the default policies will be documented here when they ship.
