"""C-7: the trace keeps typed text only when the field is known not to be secure (A-6.9)."""

from __future__ import annotations

import pytest

from anydive.loop.agent import _trace_args
from anydive.proto import Command, CommandState, CommandType


def command(ctype: CommandType, args: dict[str, object]) -> Command:
    return Command(id="c1", batch="c1", revision=1, state=CommandState.READY, type=ctype, args=args)


@pytest.mark.parametrize("secure", [True, None])
def test_text_into_a_secure_or_unknown_field_is_stored_as_its_length(secure: bool | None) -> None:
    got = _trace_args(command(CommandType.TEXT, {"text": "hunter22"}), secure)
    assert got == {"text_length": 8}


def test_text_into_a_known_plain_field_is_kept() -> None:
    assert _trace_args(command(CommandType.TEXT, {"text": "Ada"}), False) == {"text": "Ada"}


def test_other_commands_keep_their_args() -> None:
    args = {"x": 1, "y": 2, "button": "left", "count": 1}
    assert _trace_args(command(CommandType.CLICK, args), None) == args
