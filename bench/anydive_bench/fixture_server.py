"""Loopback fixture server (A-9.1): static pages from ``fixtures/web`` plus a state store.

Pages report what the user did through ``/api/state/<run>/<key>``, so the bench can check
``http_json`` assertions without trusting the agent (D-10):

- ``GET /api/state/<run>/<key>`` returns the stored JSON (404 when absent).
- ``POST`` or ``PUT /api/state/<run>/<key>`` stores the JSON body (at most 64 KiB).
- ``DELETE /api/state/<run>`` forgets a run; ``DELETE /api/state/<run>/<key>`` one key.

State is in memory and per run id, so parallel runs never see each other's state.
"""

from __future__ import annotations

import json
import re
import threading
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from anydive_bench.tasks import BENCH_DIR

WEB_DIR = BENCH_DIR / "fixtures" / "web"
MAX_BODY = 64 * 1024
_STATE_PATH = re.compile(r"^/api/state/([A-Za-z0-9._:-]{1,64})(?:/([A-Za-z0-9._-]{1,64}))?/?$")


class StateStore:
    """Thread-safe JSON values by (run, key)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, run: str, key: str) -> Any | None:
        """The stored value, or None."""
        with self._lock:
            return self._data.get(run, {}).get(key)

    def put(self, run: str, key: str, value: Any) -> None:
        """Store a value."""
        with self._lock:
            self._data.setdefault(run, {})[key] = value

    def delete(self, run: str, key: str | None = None) -> None:
        """Forget one key or a whole run."""
        with self._lock:
            if key is None:
                self._data.pop(run, None)
            else:
                self._data.get(run, {}).pop(key, None)


class _Handler(SimpleHTTPRequestHandler):
    store: StateStore

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet: the bench prints its own progress."""

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, status: HTTPStatus, value: Any) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _state_target(self) -> tuple[str, str | None] | None:
        m = _STATE_PATH.match(self.path.split("?", 1)[0])
        return (m.group(1), m.group(2)) if m else None

    def do_GET(self) -> None:
        target = self._state_target()
        if target is None:
            super().do_GET()
            return
        run, key = target
        value = self.store.get(run, key) if key else None
        if value is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "no state"})
        else:
            self._json(HTTPStatus.OK, value)

    def _write(self) -> None:
        target = self._state_target()
        if target is None or target[1] is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "use /api/state/<run>/<key>"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
            return
        try:
            value = json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "body must be JSON"})
            return
        self.store.put(target[0], target[1], value)
        self._json(HTTPStatus.OK, {"ok": True})

    do_POST = _write
    do_PUT = _write

    def do_DELETE(self) -> None:
        target = self._state_target()
        if target is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not a state path"})
            return
        self.store.delete(*target)
        self._json(HTTPStatus.OK, {"ok": True})


class FixtureServer:
    """Serve the fixtures on 127.0.0.1 in a background thread. Use as a context manager."""

    def __init__(
        self, host: str = "127.0.0.1", port: int = 0, public_host: str | None = None
    ) -> None:
        self.store = StateStore()
        handler = type("Handler", (_Handler,), {"store": self.store})
        self._server = ThreadingHTTPServer((host, port), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._public_host = public_host

    @property
    def base_url(self) -> str:
        """``http://<host>:<port>`` as the agent's browser reaches it. ``public_host`` overrides the
        listening host, e.g. ``host.docker.internal`` for the browser container."""
        host, port = self._server.server_address[:2]
        return f"http://{self._public_host or host!s}:{port}"

    @property
    def local_url(self) -> str:
        """``http://127.0.0.1:<port>``: how the bench itself reaches the server."""
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> FixtureServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
