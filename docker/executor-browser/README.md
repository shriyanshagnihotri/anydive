# executor-browser image (A-4.6)

The AnyDive executor with the browser target and headless Chromium (Debian trixie), built from
source. Used by CI and the bench (A-9). Runs as an unprivileged user; Chromium runs with
`no-sandbox` because the container is the sandbox.

```bash
# from the repo root
docker build -f docker/executor-browser/Dockerfile -t anydive-executor-browser .
docker build -f docker/executor-browser/Dockerfile --target test .   # target tests inside the image
docker run --rm anydive-executor-browser --list-targets
```

Default command: `--target browser --target-opt no-sandbox=true --addr 127.0.0.1:7878`.
Override the command to pass other flags or target options (see
`executor/targets/browser/README.md`), for example a start page:

```bash
docker run --rm --network host anydive-executor-browser \
  --target browser --target-opt no-sandbox=true --target-opt url=http://127.0.0.1:8000/form.html \
  --addr 127.0.0.1:7878
```

The executor accepts non-loopback connections only with TLS and `ANYDIVE_EXECUTOR_TOKEN` (C-1).
For a brain on the same machine use `--network host` (Linux, or Docker Desktop with host
networking) so the brain connects over loopback. For a remote brain, enable the executor's TLS
and token options and publish the port.

Build arguments: `GO_IMAGE` (default `golang:1.27-trixie`), `BASE_IMAGE` (default
`debian:trixie-slim`), `VERSION` (stamped into `--version`).
