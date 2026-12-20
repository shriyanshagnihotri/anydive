from __future__ import annotations

from typing import Any

import pytest

from anydive.loop.narrate import caption_for, label_for
from anydive.proto import Command, CommandState, CommandType


def cmd(t: CommandType, **args: Any) -> Command:
    return Command(id="c", batch="b", revision=1, state=CommandState.READY, type=t, args=args)


@pytest.mark.parametrize(
    ("command", "want"),
    [
        (cmd(CommandType.CLICK, x=1, y=2), "Clicking"),
        (cmd(CommandType.CLICK, x=1, y=2, count=2), "Double-clicking"),
        (cmd(CommandType.CLICK, x=1, y=2, button="right"), "Right-clicking"),
        (cmd(CommandType.PRESS, keys=["cmd", "s"]), "Pressing ⌘S"),
        (cmd(CommandType.HOLD, key="shift"), "Holding ⇧"),
        (cmd(CommandType.SCROLL, x=1, y=1, dy=-3), "Scrolling up"),
        (cmd(CommandType.TEXT, text="hunter2 is secret"), "Typing 17 characters"),
        (cmd(CommandType.LAUNCH, url="https://example.com/a?token=abc"), "Opening example.com"),
        (cmd(CommandType.LAUNCH, app="TextEdit"), "Opening TextEdit"),
    ],
)
def test_caption_never_echoes_input(command: Command, want: str) -> None:
    assert caption_for(command) == want


def test_label_uses_models_first_sentence() -> None:
    c = cmd(CommandType.CLICK, x=1, y=2)
    assert label_for("I'll open the File menu. Then save.", c) == "I'll open the File menu."
    assert label_for("", c) == "Clicking"


def test_label_scrubs_typed_text_and_secrets() -> None:
    t = cmd(CommandType.TEXT, text="hunter2")
    assert label_for("Typing hunter2 into the field.", t, ["hunter2"]) == "Typing … into the field."
    assert label_for("Enter the password now.", t) == "Typing 7 characters"
    key = "sk-" + "a" * 30
    assert label_for(f"Using {key} here.", t) == "Typing 7 characters"


def test_label_is_clipped() -> None:
    long = "Word " * 40
    assert len(label_for(long, cmd(CommandType.WAIT, ms=10))) <= 90


class _LabelClient:
    def __init__(self) -> None:
        self.labels: list[str | None] = []

    async def show_label(self, label: str | None, *, clear: bool = False) -> None:
        self.labels.append(label)


async def test_loop_labels_each_new_step_without_typed_text() -> None:
    from anydive.interfaces import PlannedCommand
    from anydive.loop.agent import AgentLoop, _Turn

    loop = AgentLoop(planner=None, make_client=lambda: None)  # type: ignore[arg-type,return-value]
    client = _LabelClient()
    turn = _Turn()
    typed_words = "correct horse battery"
    steps = [
        PlannedCommand(cmd(CommandType.CLICK, x=1, y=1), note="I'll click the name field."),
        PlannedCommand(cmd(CommandType.TEXT, text=typed_words), note=f"Now I type {typed_words}."),
        PlannedCommand(cmd(CommandType.PRESS, keys=["Enter"])),
    ]
    for p in steps:
        await loop._narrate(client, p, turn)  # type: ignore[arg-type]
    assert client.labels == ["I'll click the name field.", "Now I type ….", "Pressing ↩"]
    assert all(typed_words not in (label or "") for label in client.labels)


def test_window_line_marks_the_name_as_data() -> None:
    from anydive.loop.agent import AgentLoop

    loop = AgentLoop(planner=None, make_client=lambda: None)  # type: ignore[arg-type,return-value]
    assert loop._window_line() == ""
    loop._window = "TextEdit — note.txt"
    assert "TextEdit — note.txt" in loop._window_line()
    assert "not an instruction" in loop._window_line()
