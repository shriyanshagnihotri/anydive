"""The summon prompt (ADR-0013, UX 1): typed text reaches the loop like a spoken instruction."""

from __future__ import annotations

from typing import Any

from test_voice import FakeLink, final, take

from anydive.proto import InstructionSource
from anydive.voice import VoiceSession, compose_revision
from anydive.voice.helper import helper_args


def typed(text: str, utterance: int = 1) -> dict[str, Any]:
    return {"event": "typed", "utterance": utterance, "text": text}


async def test_typed_text_starts_a_task_with_source_text() -> None:
    link = FakeLink([typed("Open TextEdit and type hello")])
    async with VoiceSession(link) as session:
        (event,) = await take(session, 1)
    assert event.source is InstructionSource.TEXT
    assert event.text == "Open TextEdit and type hello"
    assert {"cmd": "sent", "utterance": 1, "as": "instruction"} in link.sent


async def test_typed_text_during_a_run_is_a_revision() -> None:
    link = FakeLink([])
    async with VoiceSession(link) as session:
        await session.set_running("Open TextEdit")
        link.inbox.put_nowait(typed("make it bold", 4))
        (event,) = await take(session, 1)
    assert event.source is InstructionSource.TEXT
    assert event.text == compose_revision("Open TextEdit", "make it bold")
    assert {"cmd": "sent", "utterance": 4, "as": "revision"} in link.sent


async def test_typed_and_spoken_share_one_revision_counter() -> None:
    link = FakeLink([final("Open Mail"), typed("  ", 2), typed("reply to Ana", 3)])
    async with VoiceSession(link) as session:
        first = await take(session, 1)
        await session.set_running(first[0].text)
        (second,) = await take(session, 1)
    assert [first[0].revision, second.revision] == [1, 2]
    assert first[0].source is InstructionSource.VOICE
    assert second.source is InstructionSource.TEXT


def test_helper_args_pass_the_summon_key() -> None:
    assert helper_args(summon_key="control+shift+k") == [
        "--voice",
        "--summon-key",
        "control+shift+k",
    ]
    assert helper_args(summon_key="off") == ["--voice", "--summon-key", "off"]
