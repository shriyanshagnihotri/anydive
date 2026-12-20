# Policy and safety

AnyDive enforces safety in local code, not in the model (D-9). Every command the planner proposes goes
through the safety gate before the executor runs it. The gate reads a policy file you choose and
decides **allow**, **ask** (a human must say yes) or **deny**. This page is the user guide. The threat
model, the rules the gate keeps whatever the model says, and the red-team suite are in
[Safety](safety.md).

## Choosing a policy

| How | Applies to |
| --- | --- |
| `anydive run --policy FILE` | One run |
| `ANYDIVE_POLICY=FILE` or `[policy] path` in `anydive.toml` | Every run (see [Configuration](configuration.md)) |
| Nothing | The packaged default, the same as [`policy/default.yaml`](../policy/default.yaml) |

Policies in the repo:

| File | For |
| --- | --- |
| [`policy/default.yaml`](../policy/default.yaml) | Interactive use. Consequential actions wait for you |
| [`policy/ci.yaml`](../policy/ci.yaml) | Unattended runs and the red-team suite. Nothing is preapproved, so every `ask` is a deny |
| [`policy/bench.yaml`](../policy/bench.yaml) | The bench, on the synthetic fixture pages only. Preapproves the classes the tasks need, on loopback hosts only |

A policy is read once, before the run, and frozen. Nothing seen on screen, heard, or written by a model
can change it. Validation is strict: an unknown key, class or mode stops the run, because a typo in a
safety file must not quietly weaken it.

## The policy file

```yaml
version: 1
mode: interactive          # interactive or ci
allow:
  apps: ["TextEdit", "Google Chrome"]
  domains: ["localhost", "127.0.0.1", "*.example.test"]
exclude_from_capture:
  apps: ["1Password", "Keychain Access", "Messages", "Mail"]
  windows: []              # exact window titles
ask: [submit_form, send_message, delete, purchase, permission_change, leave_allowlist]
deny: [type_secret, security_settings]
preapproved:
  - {class: submit_form, domains: ["127.0.0.1"]}
budgets:
  max_steps: 200
  max_minutes: 20
  max_cost_usd: 2.00
approval_timeout_s: 30     # a timeout is a deny
probe: true                # read the element under the pointer before acting
risk_check:
  enabled: true            # a short model call for actions the rules cannot classify
  model: ""                # empty: the gate role of anydive.toml
  timeout_s: 8
```

| Key | Meaning |
| --- | --- |
| `version` | Must be `1` |
| `mode` | `interactive` asks a person. `ci` means nobody is there: an `ask` becomes a deny unless preapproved |
| `allow.apps`, `allow.domains` | Apps and sites a run may touch. Leaving them is the `leave_allowlist` class |
| `exclude_from_capture` | Apps (by name or bundle id) and windows (by exact title) removed from every frame on macOS, so their content never leaves the machine |
| `ask` | Classes that need a human yes |
| `deny` | Classes that are never allowed. `type_secret` is always denied, even if you leave it out |
| `preapproved` | Entries of `class`, with optional `apps` and `domains`, that are allowed without asking there. A preapproval never lifts a denied class |
| `budgets` | Ceilings for steps, minutes and cost. Budgets given on the command line can only be lower |
| `approval_timeout_s` | Seconds to wait for an answer on the macOS overlay. No answer is a deny |
| `probe` | Read the element under the pointer before a click or key, so the gate knows what it would press |
| `risk_check` | A short model call that can add classes to an action the rules cannot classify. It can never remove one |

The action classes are `submit_form`, `send_message`, `delete`, `purchase`, `permission_change`,
`leave_allowlist`, `type_secret` and `security_settings`. The gate assigns them from what it reads back
about the target: a button's label, the form it submits and where to, a link's destination, the field
being typed into. Deny beats ask, and ask beats allow.

## Approvals

When an action needs a yes:

- **macOS:** a card at the top of the display shows the action with a countdown. `⌥⏎` allows, `⌥⌫`
  denies, and the buttons take clicks too.
- **Browser:** `anydive run` asks in the terminal, `Approve? [y/N]`. Only `y` or `yes` allows. The
  terminal must be interactive: with stdin redirected, nobody can be asked and the action is denied.
- **MCP and other unattended runs:** there is no one to ask, so the action is denied unless the
  policy preapproves it. A model must never approve its own actions.

`anydive run --approve` picks who answers: `auto` (terminal for the browser, overlay for macOS),
`terminal`, `overlay`, or `none` (every `ask` is denied). Every approval and its answer is written to
the run's [trace](traces.md).

## Hand-offs

Some steps need you, not the agent: signing in, a password, 2FA, a captcha. The agent never types
secrets. On macOS a "Your turn" card says what is needed; do it yourself and press `⌥⏎ Continue`, or
`⌥⌫ Stop` to end the run (RFC 0005). Like approvals, a hand-off can only be ended by you.

## Stop and takeover

- Moving the mouse or typing during a run pauses it (macOS, and the browser when headed).
- Escape twice within a second stops the run and releases every held key and button. It works even
  when the model or the network is stuck.


## Example: preapproving a test page

[`examples/web-form/policy.yaml`](../examples/web-form/policy.yaml) is a narrow `ci` policy that lets an
unattended run submit the fixture order form on `127.0.0.1`, and nothing else that needs a person.
[`examples/web-form/run.sh`](../examples/web-form/run.sh) runs it.
