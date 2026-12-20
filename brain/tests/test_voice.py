"""Voice front (ADR-0014): helper messages to instruction events, and the loop seam.

The helper's output is replayed from a fixture recorded with the real ``anydive-shim --voice``
(on-device transcription of a synthetic ``say`` voice), so no microphone or network is needed.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.interfaces import InstructionEvent, ModelEvent, ModelRequest
from anydive.loop import AgentLoop, LoopTimings
from anydive.loop.client import ExecutorClient
from anydive.planner.claude import ClaudePlanner
from anydive.proto import CaptureOptions, ImageFormat, InstructionSource, TraceEvent, TraceKind
from anydive.proto import RunOutcome as Outcome
from anydive.voice import VoiceSession, compose_revision, find_helper, is_filler
from anydive.voice.helper import SubprocessHelper, helper_args, parse_line
from anydive.voice.live import Console

FIXTURE = Path(__file__).parent / "fixtures" / "voice" / "hands_free_three_utterances.jsonl"
CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, takeover_quiet_s=0.3)


class FakeLink:
    """Replays helper messages; records the commands sent back."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        for message in messages:
            self.inbox.put_nowait(message)
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        while (message := await self.inbox.get()) is not None:
            yield message

    async def send(self, command: dict[str, Any]) -> None:
        self.sent.append(command)

    async def close(self) -> None:
        self.closed = True
        self.inbox.put_nowait(None)


def recorded() -> list[dict[str, Any]]:
    return [m for line in FIXTURE.read_bytes().splitlines() if (m := parse_line(line))]


def final(text: str, utterance: int = 1) -> dict[str, Any]:
    return {"event": "final", "utterance": utterance, "text": text, "final_ms": 80}


async def take(session: VoiceSession, n: int) -> list[InstructionEvent]:
    it = session.instructions()
    return [await asyncio.wait_for(anext(it), 2) for _ in range(n)]


@pytest.mark.parametrize(
    ("text", "filler"),
    [("um", True), ("Uh, hmm.", True), ("", True), ("um open Safari", False), ("Stop.", False)],
)
def test_fillers_are_recognised(text: str, filler: bool) -> None:
    assert is_filler(text) is filler


def test_revision_keeps_the_original_instruction() -> None:
    text = compose_revision("Open TextEdit and type hello", " make it bold ")
    assert text == 'Open TextEdit and type hello\n\nThe user then said: "make it bold"'


def test_parse_line_accepts_only_event_objects() -> None:
    assert parse_line(b'{"event":"state","state":"idle"}') == {"event": "state", "state": "idle"}
    assert parse_line(b"[1, 2]") is None
    assert parse_line(b"not json") is None
    assert parse_line(b'{"cmd":"run"}') is None


def test_helper_args() -> None:
    assert helper_args() == ["--voice"]
    assert helper_args(hotkey="right_command", hands_free=True, locale="en-GB") == [
        "--voice",
        "--hotkey",
        "right_command",
        "--hands-free",
        "--locale",
        "en-GB",
    ]


def test_find_helper_honours_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = tmp_path / "anydive-shim"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setenv("ANYDIVE_SHIM", str(binary))
    assert find_helper() == binary
    assert find_helper(str(binary)) == binary


async def test_recorded_session_gives_an_instruction_then_a_revision() -> None:
    link = FakeLink([])
    seen: list[dict[str, Any]] = []
    async with VoiceSession(link, on_message=seen.append) as session:
        messages = recorded()
        first_final = next(i for i, m in enumerate(messages) if m["event"] == "final")
        for message in messages[: first_final + 1]:
            link.inbox.put_nowait(message)
        (task,) = await take(session, 1)
        assert task.source is InstructionSource.VOICE
        assert task.revision == 1
        assert task.text == "Open text edit anti-pillow."
        assert session.ready is not None and session.ready["engine"] == "speech_transcriber"
        await session.set_running(task.text)
        for message in messages[first_final + 1 :]:
            link.inbox.put_nowait(message)
        (revision,) = await take(session, 1)
    assert revision.revision == 2
    assert revision.text == compose_revision(task.text, "Actually, make it bold.")
    assert link.closed
    assert {"cmd": "sent", "utterance": 1, "as": "instruction"} in link.sent
    assert {"cmd": "sent", "utterance": 2, "as": "revision"} in link.sent
    assert {"cmd": "run", "state": "running", "label": "Open text edit anti-pillow."} in link.sent
    assert any(m["event"] == "partial" for m in seen)


async def test_fillers_and_empty_finals_are_dropped() -> None:
    link = FakeLink([final("Um."), final("", 2), final("Open Safari", 3)])
    async with VoiceSession(link) as session:
        (event,) = await take(session, 1)
    assert event.text == "Open Safari"
    assert event.revision == 1
    assert [c for c in link.sent if c["cmd"] == "sent"] == [
        {"cmd": "sent", "utterance": 3, "as": "instruction"}
    ]


async def test_errors_are_kept_and_the_end_is_signalled() -> None:
    link = FakeLink([{"event": "error", "code": "mic_denied", "detail": "off"}])
    async with VoiceSession(link) as session:
        link.inbox.put_nowait(None)
        await asyncio.wait_for(session.ended.wait(), 2)
        assert session.errors == [{"event": "error", "code": "mic_denied", "detail": "off"}]


async def test_set_running_none_returns_to_new_instructions() -> None:
    link = FakeLink([])
    async with VoiceSession(link) as session:
        await session.set_running("Open TextEdit")
        assert session.running
        await session.set_running(None)
        link.inbox.put_nowait(final("Open Mail"))
        (event,) = await take(session, 1)
    assert event.text == "Open Mail"
    assert {"cmd": "run", "state": "idle"} in link.sent


def test_console_prints_partials_on_one_line() -> None:
    import io

    out = io.StringIO()
    console = Console(out)
    console({"event": "ready", "locale": "en-US", "hotkey": "right_option"})
    console({"event": "partial", "text": "Open"})
    console({"event": "final", "text": "Open Safari", "final_ms": 80})
    text = out.getvalue()
    assert "hold right option to talk" in text
    assert "\rhearing: Open" in text or "hearing: Open" in text
    assert text.endswith("heard: Open Safari  [80 ms after you stopped]\n")


# --- loop seam --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-voice"))


class SlowFirstTurn(ScriptedProvider):
    """Waits before its first turn so a spoken revision arrives mid-call."""

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        events = await super().stream(request)
        first = len(self.requests) == 1

        async def gen() -> AsyncIterator[ModelEvent]:
            if first:
                await asyncio.sleep(5)
            async for event in events:
                yield event

        return gen()


class MemorySink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)


async def test_spoken_revision_cancels_the_turn_with_source_voice(
    mock_bin: Path, tmp_path: Path
) -> None:
    finish = ("tf", "finish", {"outcome": "done", "reason": "finished"})
    provider = SlowFirstTurn(turn(("t1", "type", {"text": "old"})), turn(finish))
    link = FakeLink([])
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url, VoiceSession(link) as voice:
        planner = ClaudePlanner(provider, "scripted")
        loop = AgentLoop(
            planner, lambda: ExecutorClient(url, CAPTURE), timings=FAST, voice=voice, trace=sink
        )
        await voice.set_running("Type hello")
        task = asyncio.create_task(loop.run("Type hello", source=InstructionSource.VOICE))
        await asyncio.sleep(0.5)
        link.inbox.put_nowait(final("make it bold"))
        outcome = await asyncio.wait_for(task, 30)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.revision == 2
    rows = [e.row for e in sink.events if e.kind is TraceKind.INSTRUCTION]
    assert [r["source"] for r in rows] == ["voice", "voice"]
    assert rows[1]["text"] == compose_revision("Type hello", "make it bold")
    second = provider.requests[1].messages
    assert second[0]["content"][0]["text"].startswith("Task: Type hello")


# --- the real helper (macOS 26+, local only) --------------------------------------------------


@pytest.mark.needs_permission
@pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("ANYDIVE_VOICE_E2E") != "1",
    reason="set ANYDIVE_VOICE_E2E=1 on macOS 26+ with anydive-shim built; shows the pill",
)
async def test_real_helper_transcribes_a_file(tmp_path: Path) -> None:
    wav = synthesize(tmp_path, "Open Safari and search for the weather.")
    link = SubprocessHelper(find_helper(), helper_args(hands_free=True, input_file=wav))
    await link.start()
    seen: list[dict[str, Any]] = []
    async with VoiceSession(link, on_message=seen.append) as session:
        (event,) = await take_slowly(session)
    assert "safari" in event.text.lower() and "weather" in event.text.lower()
    finals = [m for m in seen if m["event"] == "final"]
    assert finals and finals[0]["final_ms"] < 500, json.dumps(finals)


def synthesize(folder: Path, text: str) -> Path:
    """A spoken WAV made with macOS ``say`` (16 kHz mono)."""
    say, convert = shutil.which("say"), shutil.which("afconvert")
    assert say is not None and convert is not None
    aiff, wav = folder / "u.aiff", folder / "u.wav"
    subprocess.run([say, "-o", str(aiff), text], check=True)  # noqa: S603
    fmt = ["-f", "WAVE", "-d", "LEI16@16000", "-c", "1"]
    subprocess.run([convert, *fmt, str(aiff), str(wav)], check=True)  # noqa: S603
    return wav


async def take_slowly(session: VoiceSession) -> list[InstructionEvent]:
    it = session.instructions()
    return [await asyncio.wait_for(anext(it), 20)]
