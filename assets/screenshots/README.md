# Screenshots

Images used by the README and the docs site. Each one shows only synthetic content, never a real
screen (rule R-8):

| File | What it shows | How it was made |
| --- | --- | --- |
| `browser-run.png` | Two frames from a recorded browser run on `bench/fixtures/web/form.html` | `anydive run --record`, frames 5 and 7, put side by side |
| `trace-report.png` | The top of the HTML trace report for that run | `anydive trace export last --html`, captured with headless Chrome |
| `bench-report.png` | The summary table of the `r1-macos` bench report of 2026-12-21 | `anydive bench report`, captured with headless Chrome; numbers only |
