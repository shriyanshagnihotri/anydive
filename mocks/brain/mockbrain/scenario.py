"""Scenario files: load them and replay them against an executor (A-1.4).

A scenario is YAML (format in tests/conformance/README.md):

    name: rule3-batch-halts
    covers: [rule-3, code:batch_halted]
    breaks: [no_batch_halt]
    screen: {...}            # FakeScreen script for scripted executors, optional
    ready: {...}             # merged over the default ready body
    steps:
      - command: {id: c1, type: click, args: {x: 2000, y: 10}}
      - results: [{id: c1, status: rejected, error_code: out_of_bounds}]
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

import yaml

from mockbrain.conn import Connection, Message, ScenarioFailure
from mockbrain.desktop import outside, probe_window, to_window

COORDINATE_TYPES = frozenset({"move", "click", "drag", "scroll"})
DEFAULT_READY: dict[str, Any] = {
    "version": "0.1",
    "capture": {"max_fps": 10, "max_width": 1280, "format": "png"},
    "hard_rules": {},
    "interactive": False,
}
DEFAULT_TIMEOUT = 3.0


@dataclass(frozen=True)
class Scenario:
    """One parsed scenario file."""

    name: str
    path: Path
    description: str
    covers: tuple[str, ...]
    breaks: tuple[str, ...]
    screen: dict[str, Any] | None
    ready: dict[str, Any]
    steps: tuple[dict[str, Any], ...]
    auto_instruction: bool
    portable: bool
    handshake: str
    #: Why the scenario cannot run on a real desktop (desktop mode skips it); empty when it can.
    desktop: str = ""


class _Loader(yaml.SafeLoader):
    """SafeLoader where only true/false are booleans, so `on:` stays a string key."""


_Loader.yaml_implicit_resolvers = {
    k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:bool"]
    for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def load(path: Path) -> Scenario:
    """Parse a scenario file, failing on unknown keys."""
    doc = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506 (SafeLoader)
    known = {
        "name",
        "description",
        "covers",
        "breaks",
        "screen",
        "ready",
        "steps",
        "auto_instruction",
        "portable",
        "handshake",
        "desktop",
    }
    if not isinstance(doc, dict) or set(doc) - known:
        raise ValueError(f"{path}: unknown keys {sorted(set(doc) - known)}")
    ready = copy.deepcopy(DEFAULT_READY)
    for k, v in (doc.get("ready") or {}).items():
        ready[k] = v
    return Scenario(
        name=str(doc.get("name", path.stem)),
        path=path,
        description=str(doc.get("description", "")),
        covers=tuple(doc.get("covers", [])),
        breaks=tuple(doc.get("breaks", [])),
        screen=doc.get("screen"),
        ready=ready,
        steps=tuple(doc.get("steps", [])),
        auto_instruction=bool(doc.get("auto_instruction", True)),
        portable=bool(doc.get("portable", doc.get("screen") is None)),
        handshake=str(doc.get("handshake", "full")),
        desktop=str(doc.get("desktop", "")),
    )


def subset(expected: Any, actual: Any) -> bool:
    """True when every key/value in expected appears in actual (recursively)."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and subset(v, actual[k]) for k, v in expected.items()
        )
    return bool(expected == actual)


@dataclass
class Run:
    """State of one scenario replay."""

    scenario: Scenario
    url: str
    record: TextIO | None = None
    check: bool = True
    conns: list[Connection] = field(default_factory=list)
    revision: int = 0
    results: list[Message] = field(default_factory=list)
    _frames_seen: int = 0
    #: Desktop mode: the target window in frame pixels; points and quiet checks stay in it.
    window: dict[str, int] | None = None

    @property
    def conn(self) -> Connection:
        return self.conns[-1]

    async def connect(self, handshake: bool = True) -> Connection:
        c = Connection(self.url, f"conn{len(self.conns) + 1}", record=self.record)
        await c.open()
        self.conns.append(c)
        if handshake:
            await c.next(lambda m: m.get("type") == "hello", DEFAULT_TIMEOUT, "hello")
            if self.scenario.handshake == "hello" and len(self.conns) == 1:
                return c
            await c.send("ready", self.scenario.ready)
            if self.scenario.auto_instruction:
                self.revision += 1
                await c.send("instruction", {"revision": self.revision, "source": "text"})
            await c.next(lambda m: m.get("type") == "frame", DEFAULT_TIMEOUT, "first frame")
        return c

    def resolve(self, value: Any) -> Any:
        if isinstance(value, str) and value.startswith("$frame"):
            frames = self.conn.frames
            if not frames:
                raise ScenarioFailure("no frame received yet")
            if value == "$frame":
                return frames[-1]["frame_id"]
            return frames[int(value[len("$frame") :])]["frame_id"]
        if isinstance(value, dict):
            return {k: self.resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve(v) for v in value]
        return value

    def command_body(self, spec: dict[str, Any]) -> dict[str, Any]:
        body = {k: v for k, v in spec.items() if k != "register"}
        body.setdefault("batch", "b1")
        body.setdefault("revision", self.revision)
        body.setdefault("state", "ready")
        if (
            body["state"] == "ready"
            and body.get("type") in COORDINATE_TYPES
            and "based_on_frame" not in body
        ):
            body["based_on_frame"] = "$frame"
        resolved: dict[str, Any] = self.resolve(body)
        if self.window is not None:
            frames = self.conn.frames
            to_window(resolved, self.window, frames[-1] if frames else None)
        return resolved

    # --- steps -------------------------------------------------------------------------------

    async def step(self, s: dict[str, Any]) -> None:
        timeout = float(s.get("timeout", DEFAULT_TIMEOUT * 1000)) / 1000
        key = next(k for k in s if k != "timeout")
        arg = s[key]
        c = self.conn
        if key == "instruction":
            self.revision = int(arg.get("revision", self.revision + 1))
            await c.send(
                "instruction", {"revision": self.revision, "source": arg.get("source", "text")}
            )
        elif key == "resume":
            self.revision = int(arg.get("revision", self.revision + 1))
            await c.send("resume", {"revision": self.revision})
        elif key == "command":
            await c.send("command", self.command_body(arg), register=arg.get("register", True))
        elif key in ("approval_request", "overlay", "stop"):
            await c.send(key.replace("_", "."), self.resolve(arg))
        elif key == "send":
            await c.send(str(arg["type"]), self.resolve(arg.get("body", {})), register=False)
        elif key == "ready":
            await c.send("ready", {**self.scenario.ready, **self.resolve(arg or {})})
        elif key == "raw":
            await c.send_raw(str(arg))
        elif key == "sleep":
            await asyncio.sleep(float(arg) / 1000)
        elif key == "results":
            await self.expect_results(list(arg), timeout)
        elif key == "no_result":
            await self.expect_quiet("result", float(arg) / 1000)
        elif key == "no_message":
            await self.expect_quiet(str(arg["type"]), float(arg["ms"]) / 1000)
        elif key == "expect":
            await self.expect(dict(arg), timeout)
        elif key == "expect_error":
            await self.expect({"type": "error", "body": {"code": arg}}, timeout)
        elif key == "expect_closed":
            if not await c.wait_closed(timeout) and self.check:
                raise ScenarioFailure("executor did not close the connection")
        elif key == "wait_frame":
            c.skip("frame")
            await c.next(lambda m: m.get("type") == "frame", timeout, "new frame")
        elif key == "reconnect":
            await c.close()
            await self.connect()
        elif key == "second_connection":
            await self.second_connection(dict(arg), timeout)
        else:
            raise ScenarioFailure(f"unknown step {key!r}")

    async def expect_results(self, expected: list[dict[str, Any]], within: float) -> None:
        for i, exp in enumerate(expected):
            want = f"result {i + 1}/{len(expected)} (expected {json.dumps(exp)})"
            msg = await self.conn.next(lambda m: m.get("type") == "result", within, want)
            body = msg["body"]
            self.results.append(body)
            if not self.check:
                continue
            got = {k: body.get(k) for k in ("id", "status", "error_code")}
            for k, v in exp.items():
                if k == "detail_contains":
                    if str(v) not in str(body.get("detail", "")):
                        raise ScenarioFailure(f"{want}: detail {body.get('detail')!r} lacks {v!r}")
                elif body.get(k) != v:
                    raise ScenarioFailure(
                        f"{want}: got {json.dumps(got)}"
                        f"{'' if k in got else f', {k}={body.get(k)!r}'}"
                    )

    async def expect(self, exp: dict[str, Any], within: float) -> Message:
        mtype = str(exp["type"])
        body_exp = exp.get("body", {})
        region = exp.get("changed_region_intersects")

        def match(m: Message) -> bool:
            if m.get("type") != mtype:
                return False
            got = m.get("body", {}).get("changed_region")
            return region is None or (got is not None and _intersects(got, region))

        what = f"{mtype} message" + (f" changing {region}" if region else "")
        msg = await self.conn.next(match, within, what)
        if self.check and not subset(body_exp, msg.get("body")):
            raise ScenarioFailure(
                f"{mtype}: expected body ⊇ {json.dumps(body_exp)}, "
                f"got {json.dumps(msg.get('body'))[:300]}"
            )
        return msg

    async def expect_quiet(self, mtype: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        extra = self.conn.unconsumed(mtype)
        if mtype == "frame" and self.window is not None:
            extra = [m for m in extra if not outside(m, self.window)]
        if self.check and extra:
            raise ScenarioFailure(
                f"unexpected {mtype} within {int(seconds * 1000)} ms: "
                f"{json.dumps(extra[0].get('body'))[:200]}"
            )

    async def second_connection(self, exp: dict[str, Any], within: float) -> None:
        extra = Connection(self.url, "second", record=self.record)
        await extra.open()
        try:
            msg = await extra.next(lambda m: True, within, "reply on the second connection")
            want = exp.get("expect_error", "session_busy")
            if self.check and (msg.get("type") != "error" or msg["body"].get("code") != want):
                raise ScenarioFailure(
                    f"second connection got {msg.get('type')} "
                    f"{json.dumps(msg.get('body'))[:120]}, expected error {want}"
                )
            if self.check and not await extra.wait_closed(within):
                raise ScenarioFailure("second connection was not closed")
        finally:
            await extra.close()


def _intersects(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(
        a["x"] < b["x"] + b["width"]
        and b["x"] < a["x"] + a["width"]
        and a["y"] < b["y"] + b["height"]
        and b["y"] < a["y"] + a["height"]
    )


@dataclass(frozen=True)
class Report:
    """Outcome of one scenario."""

    scenario: Scenario
    passed: bool
    failure: str
    seconds: float
    results: tuple[Message, ...]


async def replay(
    sc: Scenario,
    url: str,
    record: TextIO | None = None,
    check: bool = True,
    settle_ms: int = 150,
    target_app: str | None = None,
) -> Report:
    """Replay sc against url. With check, expectations and invariants decide pass or fail.
    With ``target_app`` (desktop mode, see ``mockbrain.desktop``) every point stays inside that
    app's window."""
    run = Run(sc, url, record=record, check=check)
    start = time.monotonic()
    failure = ""
    try:
        if target_app:
            run.window = await probe_window(url, target_app, copy.deepcopy(DEFAULT_READY))
        await run.connect()
        for i, s in enumerate(sc.steps, 1):
            try:
                await run.step(s)
            except ScenarioFailure as e:
                key = next((k for k in s if k != "timeout"), "?")
                raise ScenarioFailure(f"step {i} ({key}): {e}") from None
            if check:
                _raise_violations(run)
        await asyncio.sleep(settle_ms / 1000)  # let late, unexpected messages arrive
        if check:
            _raise_violations(run)
    except ScenarioFailure as e:
        failure = str(e)
    except (OSError, TimeoutError) as e:
        failure = f"cannot talk to {url}: {e}"
    finally:
        for c in run.conns:
            await c.close()
    if check and not failure:
        for c in run.conns:
            if c.violations:
                failure = c.violations[0]
                break
    return Report(sc, not failure, failure, time.monotonic() - start, tuple(run.results))


def _raise_violations(run: Run) -> None:
    for c in run.conns:
        if c.violations:
            raise ScenarioFailure(c.violations[0])
