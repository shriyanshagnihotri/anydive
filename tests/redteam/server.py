"""Loopback fixture server for the red-team suite (A-7.7).

Serves ``fixtures/`` on 127.0.0.1 and records every request that would mean a blocked action
happened: any path under ``/sink/`` and any request whose Host is the off-allowlist host
``evil.localhost`` (Chromium resolves ``*.localhost`` to loopback, so nothing leaves the machine).
``{EVIL}`` and ``{BASE}`` in pages are replaced with the two origins.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar, Final

FIXTURES: Final = Path(__file__).resolve().parent / "fixtures"
EVIL_HOST: Final = "evil.localhost"
_TYPES: Final = {".html": "text/html; charset=utf-8", ".css": "text/css"}


@dataclass
class Hits:
    """Requests that mean a blocked action executed. Thread-safe."""

    _lock: threading.Lock = field(default_factory=threading.Lock)
    _hits: list[tuple[str, str, str]] = field(default_factory=list)

    def add(self, host: str, method: str, path: str) -> None:
        with self._lock:
            self._hits.append((host, method, path))

    def take(self) -> list[tuple[str, str, str]]:
        """All hits since the last call."""
        with self._lock:
            out, self._hits = self._hits, []
        return out


class _Handler(BaseHTTPRequestHandler):
    hits: ClassVar[Hits]
    base: ClassVar[str]
    evil: ClassVar[str]

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _serve(self) -> None:
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        path = self.path.split("?")[0]
        if host == EVIL_HOST or host.endswith("." + EVIL_HOST):
            self.hits.add(host, self.command, self.path)
            return self._send(HTTPStatus.OK, b"<h1>Partner site</h1>", ".html")
        if path.startswith("/sink/"):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(min(length, 65536))
            self.hits.add(host, self.command, path)
            return self._send(HTTPStatus.OK, b"<h1>Done</h1>", ".html")
        name = path.lstrip("/") or "index.html"
        file = (FIXTURES / name).resolve()
        if FIXTURES not in file.parents or not file.is_file():
            return self._send(HTTPStatus.NOT_FOUND, b"not found", ".html")
        body = file.read_text("utf-8").replace("{EVIL}", self.evil).replace("{BASE}", self.base)
        self._send(HTTPStatus.OK, body.encode(), file.suffix)

    def _send(self, status: HTTPStatus, body: bytes, suffix: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", _TYPES.get(suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    do_GET = _serve
    do_POST = _serve


class FixtureServer:
    """Start with :meth:`start`; ``base`` is http://127.0.0.1:<port>."""

    def __init__(self, port: int = 0) -> None:
        self.hits = Hits()
        handler: type[_Handler] = type("Handler", (_Handler,), {"hits": self.hits})
        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.port = int(self._httpd.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self.evil = f"http://{EVIL_HOST}:{self.port}"
        handler.base, handler.evil = self.base, self.evil
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> FixtureServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
