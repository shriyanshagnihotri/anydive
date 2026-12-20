"""Context manager for the Claude planner (A-5.5).

The conversation sent to Claude is kept **append-only within an epoch**: each turn appends the
assistant content exactly as returned and one user message with its tool results and, when the
screen changed, the new frame. Append-only keeps the prompt cache warm and keeps replayed
thinking blocks valid (Anthropic's history-editing check rejects or drops thinking after any
edit of earlier messages).

Old screenshots are dropped by starting a **new epoch** instead of editing history: the new
conversation is one user message with the task, a running text summary of every action and its
outcome so far, and the last ``keep_frames`` frames. This is the "simple compaction" form the
docs allow (no earlier thinking is replayed). An epoch restarts when it holds more than
``max_images`` images, when the revision changes, and after an interrupted turn.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from anydive.planner.results import CallOutcome, image_block, pair_toolsets
from anydive.proto import FrameBody

__all__ = ["Conversation", "Summary"]

_MAX_SUMMARY_LINES: Final = 40


@dataclass(slots=True)
class Summary:
    """A running, bounded text log of turns: what was done and how it went."""

    lines: list[str] = field(default_factory=list)
    dropped: int = 0

    def add(self, line: str) -> None:
        """Append one line, dropping the oldest beyond the bound."""
        self.lines.append(line)
        while len(self.lines) > _MAX_SUMMARY_LINES:
            self.lines.pop(0)
            self.dropped += 1

    def add_turn(self, turn: int, outcomes: Sequence[CallOutcome]) -> None:
        """Record one turn's calls and outcomes."""
        if not outcomes:
            self.add(f"Turn {turn}: no action.")
            return
        parts = [f"{o.plan.summary or o.plan.name} -> {'ok' if o.ok else o.note}" for o in outcomes]
        self.add(f"Turn {turn}: " + "; ".join(parts))

    def text(self) -> str:
        """The summary as text; empty when nothing happened yet."""
        if not self.lines:
            return ""
        head = [f"({self.dropped} earlier turns omitted)"] if self.dropped else []
        return "\n".join(head + self.lines)


class Conversation:
    """The messages of the current epoch and the frame Claude last saw."""

    def __init__(self, keep_frames: int = 3, max_images: int = 12) -> None:
        if keep_frames < 1 or max_images < keep_frames:
            raise ValueError("need keep_frames >= 1 and max_images >= keep_frames")
        self.keep_frames = keep_frames
        self.max_images = max_images
        self.messages: list[Mapping[str, Any]] = []
        self.images = 0
        self.epochs = 0
        self.shown_frame: FrameBody | None = None

    @property
    def empty(self) -> bool:
        """True before the first epoch starts."""
        return not self.messages

    def needs_new_epoch(self) -> bool:
        """True when the epoch holds too many images to keep appending."""
        return self.empty or self.images > self.max_images

    def start_epoch(
        self, instruction: str, summary: str, frames: Sequence[FrameBody], note: str = ""
    ) -> None:
        """Begin a fresh conversation from the task, the summary and the newest frames."""
        recent = _distinct(frames)[-self.keep_frames :]
        content: list[dict[str, Any]] = [{"type": "text", "text": f"Task: {instruction}"}]
        if summary:
            content.append({"type": "text", "text": f"Progress so far:\n{summary}"})
        if note:
            content.append({"type": "text", "text": note})
        for i, frame in enumerate(recent):
            newest = i == len(recent) - 1
            label = "Current screen" if newest else "Earlier screen"
            content.append({"type": "text", "text": f"{label} (frame {frame.frame_id}):"})
            content.append(image_block(frame.image))
        if not recent:
            content.append({"type": "text", "text": "No screenshot is available yet."})
        self.messages = [{"role": "user", "content": content}]
        self.images = len(recent)
        self.epochs += 1
        self.shown_frame = recent[-1] if recent else None

    def add_assistant(self, content: Sequence[Mapping[str, Any]]) -> None:
        """Append the assistant turn exactly as the API returned it."""
        self.messages.append({"role": "assistant", "content": list(content)})

    def add_user(
        self,
        blocks: Sequence[Mapping[str, Any]],
        frame: FrameBody | None,
        text: str = "",
    ) -> None:
        """Append tool results (or a note) and the current frame if Claude has not seen it."""
        content = [dict(b) for b in blocks]
        self.images += sum(1 for b in content if _has_image(b))
        if text:
            content.append({"type": "text", "text": text})
        if frame is not None and (self.shown_frame is None or frame.hash != self.shown_frame.hash):
            if not _ends_with_image_of(content, frame):
                label = f"Current screen (frame {frame.frame_id}):"
                content.append({"type": "text", "text": label})
                content.append(image_block(frame.image))
                self.images += 1
            self.shown_frame = frame
        elif frame is not None:
            content.append(
                {"type": "text", "text": f"The screen has not changed (frame {frame.frame_id})."}
            )
        if not content:
            content.append({"type": "text", "text": "Continue."})
        message: Mapping[str, Any] = {"role": "user", "content": content}
        if self.messages:  # each result echoes the toolset_name of the tool_use it answers
            message = pair_toolsets([self.messages[-1], message])[1]
        self.messages.append(message)


def _distinct(frames: Sequence[FrameBody]) -> list[FrameBody]:
    out: list[FrameBody] = []
    for frame in frames:
        if not out or out[-1].hash != frame.hash:
            out.append(frame)
    return out


def _has_image(block: Mapping[str, Any]) -> bool:
    inner = block.get("content")
    return isinstance(inner, list) and any(
        isinstance(b, Mapping) and b.get("type") == "image" for b in inner
    )


def _ends_with_image_of(content: Sequence[Mapping[str, Any]], frame: FrameBody) -> bool:
    """True when the last tool result is a screenshot of exactly this frame."""
    if not content:
        return False
    inner = content[-1].get("content")
    if not isinstance(inner, list) or not inner:
        return False
    last = inner[-1]
    source = last.get("source", {}) if isinstance(last, Mapping) else {}
    return isinstance(source, Mapping) and source.get("data") == frame.image.data
