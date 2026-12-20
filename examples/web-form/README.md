# Web form, headless browser

Fills and submits the synthetic order form in `bench/fixtures/web/form.html` with no one watching, and
checks the result from readback rather than the agent's word.

```sh
examples/web-form/run.sh
```

The script:

1. serves `bench/fixtures/web/` on `127.0.0.1:8765` for the length of the run (`PORT` changes it);
2. starts a headless browser executor if none is running (`anydive executor start --target browser`);
3. runs one task with `anydive run`, keys read from `ENV_FILE` (default `~/.anydive/env`), at most
   0.50 USD;
4. exits with `anydive run`'s status: 0 when every check passed.

Four checks decide success: the confirmation text is on screen, the summary shows plan `Pro` and
quantity `3`, and the page URL ends in `#confirmed`.

## Why it needs no approval

Submitting the order is a consequential action, so the default policy would ask you first. This run is
unattended (`--approve none`), so it uses [`policy.yaml`](policy.yaml): `ci` mode, only `127.0.0.1`
allowed, and `submit_form` and `purchase` preapproved there and nowhere else. Anything else that needs a
person is denied. Typing secrets stays denied whatever the policy says. See
[Policy and safety](../../docs/policy.md).

For the interactive version, where you approve the submit yourself, follow the
[browser quick start](../../README.md#quick-start-browser).

## Output

```text
check text_visible: pass
check element_state: pass
check element_state: pass
check url_is: pass

success: Order confirmed (ORD-9348): Ana Lima, Pro, qty 3, phone contact, terms accepted.
run 20261220-231138-5a8c52: 5 steps, $0.0506, burst gap 2065 ms
```

`anydive trace show last` summarises the run; `anydive trace export last --html -o run.html` writes a
report.
