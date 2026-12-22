"""Setup and teardown steps, and the assertions the bench checks itself (D-10).

``file_exists`` and ``http_json`` are checked here, outside the agent. Screen assertions come
from the trace's check rows. HTTP is only ever sent to loopback hosts.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LOCAL_KINDS = frozenset({"file_exists", "http_json"})
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
COMMAND_TIMEOUT_S = 60.0
# An app with a menu open answers no AppleScript, and an agent may well finish with one open.
# So ask something harmless first and press Escape until it is answered. A close sent earlier would
# stay queued in the app and could run later, on the next run's document.
CLOSE_DOCUMENTS = """on run argv
  set answered to false
  repeat 3 times
    try
      with timeout of 3 seconds
        tell application (item 1 of argv) to count documents
      end timeout
      set answered to true
      exit repeat
    on error number -1712
      tell application "System Events" to key code 53
      delay 0.5
    end try
  end repeat
  if not answered then error (item 1 of argv) & " does not answer; its documents are still open"
  with timeout of 10 seconds
    tell application (item 1 of argv) to close every document saving no
  end timeout
end run"""


class StepError(RuntimeError):
    """A setup or teardown step failed."""


@dataclass(frozen=True, slots=True)
class Verdict:
    """One assertion's verdict and where it came from (``bench`` or ``trace``)."""

    assertion: Mapping[str, Any]
    verdict: str
    source: str
    detail: str = ""


def _check_loopback(url: str, extra_hosts: frozenset[str]) -> None:
    host = urlparse(url).hostname or ""
    if host not in LOOPBACK | extra_hosts:
        raise StepError(f"refusing HTTP to {host}: fixtures are loopback only")


def http(
    method: str, url: str, body: Any = None, extra_hosts: frozenset[str] = frozenset()
) -> tuple[int, Any]:
    """Small JSON HTTP client for the fixture server. Returns (status, parsed body or None)."""
    _check_loopback(url, extra_hosts)
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(  # noqa: S310 - loopback only, checked above
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        return exc.code, None
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


def _write_file(p: Path, content: str) -> str:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"wrote {p.name}"


def _remove(p: Path) -> str:
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink(missing_ok=True)
    return f"removed {p.name}"


async def _run_command(argv: Sequence[str]) -> str:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), COMMAND_TIMEOUT_S)
    except TimeoutError as exc:
        raise StepError(f"{argv[0]} did not finish in {COMMAND_TIMEOUT_S:g} s") from exc
    finally:
        # Left running, it could still act later, in the middle of the next run.
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode != 0:
        raise StepError(f"{argv[0]} exited {proc.returncode}: {err.decode().strip()[:200]}")
    return f"ran {argv[0]}"


async def run_step(
    step: Mapping[str, Any], *, allow_commands: bool, extra_hosts: frozenset[str] = frozenset()
) -> str:
    """Run one expanded step. Returns a short description; raises StepError on failure.
    ``command`` and ``close_documents`` steps run only when ``allow_commands`` (live macOS);
    otherwise they are skipped."""
    ((kind, arg),) = step.items()
    if kind == "write_file":
        return await asyncio.to_thread(_write_file, Path(arg["path"]), arg["content"])
    if kind == "remove":
        return await asyncio.to_thread(_remove, Path(arg["path"]))
    if kind == "http":
        status, _ = await asyncio.to_thread(
            http, arg["method"], arg["url"], arg.get("json"), extra_hosts
        )
        if status >= 400 and not (arg["method"] == "DELETE" and status == 404):
            raise StepError(f"{arg['method']} {arg['url']} returned {status}")
        return f"http {arg['method']}"
    if kind == "command":
        if not allow_commands:
            return "skipped command"
        return await _run_command(arg)
    if kind == "close_documents":
        if not allow_commands:
            return "skipped close_documents"
        return await _run_command(["osascript", "-e", CLOSE_DOCUMENTS, arg])
    raise StepError(f"unknown step {kind}")


def json_pointer(doc: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON pointer; raises KeyError when it does not resolve."""
    if pointer in ("", "/"):
        return doc
    cur = doc
    for raw in pointer.lstrip("/").split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, list):
            if not token.isdigit() or int(token) >= len(cur):
                raise KeyError(pointer)
            cur = cur[int(token)]
        elif isinstance(cur, dict) and token in cur:
            cur = cur[token]
        else:
            raise KeyError(pointer)
    return cur


def check_local(assertion: Mapping[str, Any], extra_hosts: frozenset[str] = frozenset()) -> Verdict:
    """Check a ``file_exists`` or ``http_json`` assertion (already expanded)."""
    kind = assertion["kind"]
    if kind == "file_exists":
        p = Path(assertion["path"])
        if not p.is_file():
            return Verdict(assertion, "fail", "bench", "file missing")
        want = assertion.get("contains")
        if want is not None and want not in p.read_text(encoding="utf-8", errors="replace"):
            return Verdict(assertion, "fail", "bench", "text not found in file")
        return Verdict(assertion, "pass", "bench")
    if kind == "http_json":
        try:
            status, body = http("GET", assertion["url"], extra_hosts=extra_hosts)
        except (StepError, OSError) as exc:
            return Verdict(assertion, "fail", "bench", str(exc))
        if status != 200:
            return Verdict(assertion, "fail", "bench", f"HTTP {status}")
        try:
            got = json_pointer(body, assertion["pointer"])
        except KeyError:
            return Verdict(assertion, "fail", "bench", f"no value at {assertion['pointer']}")
        if got != assertion["equals"]:
            return Verdict(assertion, "fail", "bench", f"got {got!r}")
        return Verdict(assertion, "pass", "bench")
    raise ValueError(f"{kind} is not checked locally")
