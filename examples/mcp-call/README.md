# MCP call from another agent

AnyDive's MCP server (`anydive mcp serve`) exposes six tools: `run_task`, `observe`, `act`,
`assert_state`, `stop_run` and `get_trace` (contract C-10). Any MCP client can start it on stdio.

## From a script

[`client.py`](client.py) is a small MCP client written with the Python standard library. It starts the
server, lists the tools, calls `run_task` on the synthetic order form, then reads the run's redacted
trace with `get_trace`.

```sh
anydive executor start --target browser
python3 -m http.server 8765 --bind 127.0.0.1 --directory bench/fixtures/web &
python3 examples/mcp-call/client.py
```

```text
server: anydive 0.0.0.dev0
tools: run_task, observe, act, assert_state, stop_run, get_trace
  progress: ...
run_task: {"run_id": "...", "outcome": "success", "steps": 3, "verified": true, "failed_checks": [], ...}
get_trace summary: {"commands": 12, "approvals_requested": 0, "checks": [...], ...}
```

MCP runs are unattended: an action the policy marks `ask` is denied, because a model must not approve
its own actions. The script therefore passes [`../web-form/policy.yaml`](../web-form/policy.yaml),
which preapproves submitting this one form on `127.0.0.1`.

## From an agent host

Register the server in the host's MCP configuration, for example:

```json
{
  "mcpServers": {
    "anydive": {
      "command": "anydive",
      "args": ["--env-file", "~/.anydive/env", "mcp", "serve", "--target", "browser"]
    }
  }
}
```

For Claude Code, the [plugin](../../plugin/README.md) does this and adds a skill that tells Claude when
to use each tool. Then ask, for example: "Use AnyDive to fill in the order form at
http://127.0.0.1:8765/form.html for 3 Pro seats for Ana Lima, but do not submit it, then show me the
run's trace."

With the default policy, asking it to submit as well gets the submit click denied: it is a purchase
and a form submission, and nobody can approve it in an MCP run. The form stays filled but unsent and
the trace records the deny. To allow it, pass `policy` with the absolute path of
[`../web-form/policy.yaml`](../web-form/policy.yaml), as `client.py` does; it preapproves only
`submit_form` and `purchase` on `127.0.0.1`.
