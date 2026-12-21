"""Named steps: the plan Claude hands to the fast executor (A-6.8, a planner-internal C-6 schema).

Claude calls ``plan_steps`` with an ordered list of at most :data:`MAX_STEPS` steps. Each step
names one control by the label the screen shows, says what to do with it, and may say what the
screen must show afterwards. The chain runner (:mod:`.runner`) grounds, acts and checks each step
without another Claude call.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from anydive.planner.mapping import key_error, to_w3c_keys

__all__ = [
    "MAX_STEPS",
    "PLAN_STEPS_TOOL",
    "STEPS_PROMPT",
    "Expect",
    "Step",
    "parse_steps",
]

MAX_STEPS: Final = 6
Action = Literal["click", "type", "press"]
_ACTIONS: Final = frozenset({"click", "type", "press"})


@dataclass(frozen=True, slots=True)
class Expect:
    """What the screen must show after a step. Exactly one field is set."""

    text_visible: str | None = None
    url_contains: str | None = None
    #: The step's own field (``type``) or target holds this value.
    value: str | None = None
    #: The step's target is checked (True) or not (False).
    checked: bool | None = None

    def describe(self) -> str:
        if self.text_visible is not None:
            return f"text {self.text_visible!r} visible"
        if self.url_contains is not None:
            return f"URL contains {self.url_contains!r}"
        if self.value is not None:
            return f"value {self.value!r}"
        if self.checked is not None:
            return "checked" if self.checked else "not checked"
        return "nothing"


@dataclass(frozen=True, slots=True)
class Step:
    """One named step."""

    action: Action
    #: Visible label of the control (button text, link text, field label). Empty for a bare key.
    target: str = ""
    #: Optional role: button, link, textbox, checkbox, radio, combobox, tab, option, menuitem.
    role: str | None = None
    #: Text of a nearby element that tells same-named controls apart (e.g. a product name).
    near: str | None = None
    #: The text to type (``type``) or the key combination (``press``, e.g. ``Enter``).
    text: str = ""
    expect: Expect | None = None

    def describe(self) -> str:
        where = f" near {self.near!r}" if self.near else ""
        if self.action == "type" and not self.target:
            return f"type {self.text!r} into the focused element"
        if self.action == "type":
            return f"type {self.text!r} into {self.target!r}{where}"
        if self.action == "press":
            on = f" in {self.target!r}" if self.target else ""
            return f"press {self.text}{on}"
        return f"click {self.target!r}{where}"


PLAN_STEPS_TOOL: Final[Mapping[str, Any]] = {
    "name": "plan_steps",
    "description": (
        "Hand an ordered list of up to 6 steps on named, visible controls to a fast executor. It "
        "finds each control by its label, acts, and checks expect before the next step, without "
        "asking you. It stops at the first step it cannot ground or whose expect does not hold, "
        "and reports back with a new screenshot."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_STEPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": sorted(_ACTIONS)},
                        "target": {
                            "type": "string",
                            "description": "The control's label exactly as the screen shows "
                            "it: button or link text, or a field's label. Empty for a press "
                            "or a type that goes to the focused element (a document, or a "
                            "field that already has the focus).",
                        },
                        "role": {
                            "type": "string",
                            "description": "Optional: button, link, textbox, checkbox, radio, "
                            "combobox, tab, option or menuitem.",
                        },
                        "near": {
                            "type": "string",
                            "description": "Optional: visible text next to the control that "
                            "tells several controls with the same label apart.",
                        },
                        "text": {
                            "type": "string",
                            "description": "type: the text to enter (it replaces the field's "
                            "content; for a dropdown, the option). press: the key, e.g. Enter, "
                            "Tab, Escape, ctrl+a.",
                        },
                        "expect": {
                            "type": "object",
                            "description": "What must hold after the step. One of: "
                            "text_visible, url_contains, value (the field's value), checked.",
                            "properties": {
                                "text_visible": {"type": "string"},
                                "url_contains": {"type": "string"},
                                "value": {"type": "string"},
                                "checked": {"type": "boolean"},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "required": ["action"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["steps"],
        "additionalProperties": False,
    },
}

STEPS_PROMPT: Final = """
Named steps (plan_steps)
- When the next actions are clicks, typing or key presses on controls you can name by their \
visible label, call plan_steps with all of them in order (up to 6), in a response of its own. A \
fast executor runs them without asking you, checking each one, and is far quicker than single \
actions.
- Name each control exactly as the screen shows it. When several controls share a label (e.g. \
"Add to cart" on every product), set near to the text that identifies the right one.
- type replaces the field's content; for a dropdown, give the option's text.
- Give expect for every step whose result you can predict: text_visible for the text a page or \
message shows next, url_contains after navigation, value or checked for a field. A step without \
expect is only checked for having run.
- Do not plan steps whose target you cannot see yet; stop the list at the step after which the \
screen is unknown, and plan the rest from the next screenshot.
- Use the computer tools for anything else: scrolling, dragging, unlabeled controls, or after a \
step the executor could not run. You alone decide when the task is done (finish).
"""


def parse_steps(tool_input: Mapping[str, Any]) -> list[Step] | str:
    """Steps from a ``plan_steps`` call, or an error message for the model."""
    raw = _decoded(tool_input.get("steps"))
    if not isinstance(raw, list) or not raw:
        return "plan_steps needs a non-empty list of steps"
    if len(raw) > MAX_STEPS:
        return f"plan_steps takes at most {MAX_STEPS} steps"
    steps: list[Step] = []
    for i, item in enumerate(raw, 1):
        step = _one(item)
        if isinstance(step, str):
            return f"step {i}: {step}"
        steps.append(step)
    return steps


def _one(item: Any) -> Step | str:
    item = _decoded(item)
    if not isinstance(item, Mapping):
        return "must be an object"
    action = item.get("action")
    if action not in _ACTIONS:
        return f"action must be one of {sorted(_ACTIONS)}"
    # Fast models name fields loosely (A-6.9): take the obvious aliases, never guess a value.
    target = _text(_first(item, "target", "label", "name", "control", "element"))
    near = _text(item.get("near")) or None
    if not target and near and action in ("click", "type"):
        target, near = near, None  # the label went into near
    text = _first(item, "text", "value", "key", "keys")
    text = text if isinstance(text, str) else ""
    keys = ", ".join(sorted(item)) or "none"
    if action == "click" and not target:
        return f"click needs the control's label in target (got {keys})"
    if action in ("type", "press") and not text:
        return f"{action} needs text (got {keys})"
    if action == "press" and (bad := key_error(to_w3c_keys(text))):
        return f"press: {bad}"
    expect = _expect(item.get("expect"))
    if isinstance(expect, str):
        return expect
    return Step(
        action=action,
        target=target,
        role=_text(item.get("role")) or None,
        near=near,
        text=text,
        expect=expect,
    )


def _expect(raw: Any) -> Expect | str | None:
    if raw is None or raw == "":
        return None
    decoded = _decoded(raw)
    if isinstance(decoded, str):  # a bare string is the text that must be visible
        return Expect(text_visible=decoded.strip()) if decoded.strip() else None
    raw = decoded
    if not isinstance(raw, Mapping):
        return "expect must be an object"
    given = {k: v for k, v in raw.items() if v is not None}
    if len(given) > 1:
        return "expect takes one condition"
    if not given:
        return None
    ((key, value),) = given.items()
    if key == "checked":
        return Expect(checked=bool(value)) if isinstance(value, bool) else "checked is true/false"
    if isinstance(value, str) and value:
        if key == "text_visible":
            return Expect(text_visible=value)
        if key == "url_contains":
            return Expect(url_contains=value)
        if key == "value":
            return Expect(value=value)
    return f"unknown or empty expect {key!r}"


def _decoded(value: Any) -> Any:
    """``value``, or the JSON it holds when a model sent an object or list as a string."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _first(item: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return None


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def describe_steps(steps: Sequence[Step]) -> str:
    """One line per step, numbered."""
    return "\n".join(f"{i}. {s.describe()}" for i, s in enumerate(steps, 1))
