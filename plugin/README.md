# AnyDive plugin for Claude Code

Lets a Claude Code session run AnyDive tasks in a browser (or a macOS app) and read their traces.
It adds:

- the `anydive` MCP server (`anydive mcp serve`), with six tools: `run_task`, `observe`, `act`,
  `assert_state`, `stop_run`, `get_trace` (contract C-10);
- the `anydive` skill, which tells Claude when to use each tool and how to keep runs safe.

## Install

You need a checkout of this repo, Go, and [uv](https://docs.astral.sh/uv/).

1. Build the executor and install the `anydive` command:

   ```sh
   make build                                  # bin/anydive-executor (and bin/anydive-shim on macOS)
   uv tool install --editable ./brain          # puts `anydive` on your PATH
   ```

2. Put your key in `~/.anydive/env` (read by `anydive --env-file`; never commit it):

   ```sh
   mkdir -p ~/.anydive && chmod 700 ~/.anydive
   printf 'ANTHROPIC_API_KEY=...\n' > ~/.anydive/env && chmod 600 ~/.anydive/env
   ```

3. Check the machine and start a browser executor:

   ```sh
   anydive --env-file ~/.anydive/env doctor --target browser
   anydive executor start --target browser     # add --headed to watch the window
   ```

4. Add the plugin to Claude Code:

   ```sh
   claude plugin marketplace add ./plugin
   claude plugin install anydive@anydive-local
   ```

   Restart Claude Code. `claude plugin details anydive@anydive-local` lists one skill and one MCP
   server.

5. In a session, ask for a task, e.g. *"Use AnyDive to fill in the order form at
   http://127.0.0.1:8765/form.html for 3 Pro seats for Ana Lima, but do not submit it, then show
   me the run's trace."* Claude asks before calling the tools the first time. Use test pages you
   own, such as the fixtures in `bench/fixtures/web/`, never real accounts or payment pages.

   If you ask it to submit the order too, the default policy denies that click: the submit button
   is a purchase and a form submission, which need a person, and an MCP run has nobody to ask. The
   form stays filled but unsent, and the trace records the deny. To let an MCP run submit this one
   test form, pass a policy that preapproves it, e.g. *"... and submit it, with the policy
   /path/to/anydive/examples/web-form/policy.yaml"*; Claude passes it as `run_task`'s `policy`
   argument. That file preapproves `submit_form` and `purchase` on `127.0.0.1` only. Give an
   absolute path: a relative one is read from the MCP server's working directory.

To remove it: `claude plugin uninstall anydive@anydive-local` and
`claude plugin marketplace remove anydive-local`.

## How it behaves

- MCP runs are non-interactive. Any action the policy marks `ask` is denied, because a model must
  not approve its own actions, unless the run's policy preapproves it (as in step 5). Otherwise
  run such tasks with `anydive run` in a terminal, which prompts you.
- Tool results are short JSON. Frames are never returned unless `observe` gets
  `include_image: true`. Traces are redacted by default: typed text appears only as its length.
- `run_task` reports each step as MCP progress. With `wait: false` it returns a `run_id` at once;
  use `get_trace` to follow it and `stop_run` to end it.
- The server uses the browser executor by default. For macOS, change `--target browser` to
  `--target macos` in `plugin/.mcp.json` and start that executor instead.
