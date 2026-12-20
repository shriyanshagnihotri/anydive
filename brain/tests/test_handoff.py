"""Hand-off to the person (RFC 0005, ADR-0013 UX 4): an approval.request with class handoff."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor

from anydive.loop import client as client_module
from anydive.loop.client import HANDOFF_CLASS, ExecutorClient
from anydive.proto import (
    ApprovalBy,
    ApprovalDecision,
    ApprovalReplyBody,
    CaptureOptions,
    ImageFormat,
)

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock"))


class Recording(ExecutorClient):
    """Records approval requests and answers them with ``decision``."""

    def __init__(self, decision: ApprovalDecision, by: ApprovalBy = ApprovalBy.OVERLAY) -> None:
        super().__init__("ws://127.0.0.1:1/v0/session", CAPTURE)
        self.decision = decision
        self.by = by
        self.asked: list[tuple[Any, ...]] = []

    async def request_approval(
        self, command_id: str, summary: str, timeout_s: int, action_class: str | None = None
    ) -> ApprovalReplyBody:
        self.asked.append((command_id, summary, timeout_s, action_class))
        return ApprovalReplyBody(command_id=command_id, decision=self.decision, by=self.by)


async def test_handoff_asks_with_class_handoff_and_a_your_turn_line() -> None:
    client = Recording(ApprovalDecision.ALLOW)
    assert await client.request_handoff("  Sign in to your bank in Safari.  ") is True
    assert await client.request_handoff("Enter the 2FA code", timeout_s=9999) is True
    assert client.asked == [
        ("handoff-1", "Sign in to your bank in Safari, then press ⌥⏎ to continue.", 600, "handoff"),
        ("handoff-2", "Enter the 2FA code, then press ⌥⏎ to continue.", 600, "handoff"),
    ]


async def test_handoff_stop_or_timeout_is_false() -> None:
    client = Recording(ApprovalDecision.DENY)
    assert await client.request_handoff("Solve the captcha", timeout_s=5) is False
    assert client.asked[0][2] == 5
    assert HANDOFF_CLASS == "handoff"


class Silent(ExecutorClient):
    """Never answers an approval request, like a lost reply."""

    def __init__(self) -> None:
        super().__init__("ws://127.0.0.1:1/v0/session", CAPTURE)

    async def request_approval(
        self, command_id: str, summary: str, timeout_s: int, action_class: str | None = None
    ) -> ApprovalReplyBody:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


@pytest.mark.parametrize("by", [ApprovalBy.TIMEOUT, ApprovalBy.UNAVAILABLE])
async def test_only_an_overlay_allow_continues(by: ApprovalBy) -> None:
    assert await Recording(ApprovalDecision.ALLOW, by).request_handoff("Sign in") is False


async def test_a_lost_reply_stops_after_the_brain_side_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_module, "HANDOFF_GRACE_S", 0)
    started = asyncio.get_running_loop().time()
    assert await Silent().request_handoff("Sign in", timeout_s=1) is False
    assert asyncio.get_running_loop().time() - started < 3


async def test_handoff_through_the_mock_executor(mock_bin: Path, tmp_path: Path) -> None:
    for behaviour, expected in (("allow", True), ("deny", False)):
        async with mock_executor(mock_bin, tmp_path, {"approval": behaviour}) as url:
            client = ExecutorClient(url, CAPTURE)
            await client.connect()
            assert await client.request_handoff("Sign in", timeout_s=5) is expected
            await client.close()
