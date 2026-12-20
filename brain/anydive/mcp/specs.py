"""``tools/list`` entries for the six C-10 tools: names, descriptions and JSON Schemas."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

__all__ = ["TOOL_SPECS"]

_TARGET: Final = {
    "type": "string",
    "enum": ["browser", "macos"],
    "description": "Which executor to use. Default: the server's --target (browser).",
}
_ASSERTION: Final = {
    "type": "object",
    "description": (
        "A check judged from readback, never from the agent's own claim. kind is one of "
        "text_visible {text}, element_state {selector|role+name, state}, url_is {url, match?}, "
        "file_exists {path, contains?}, http_json {url, pointer?, equals}."
    ),
    "properties": {
        "kind": {
            "type": "string",
            "enum": ["text_visible", "element_state", "url_is", "file_exists", "http_json"],
        }
    },
    "required": ["kind"],
    "additionalProperties": True,
}
_READ_ONLY: Final = {"readOnlyHint": True, "openWorldHint": False}

TOOL_SPECS: Final[tuple[Mapping[str, Any], ...]] = (
    {
        "name": "run_task",
        "title": "Run a task",
        "description": (
            "Have AnyDive carry out a whole task in a browser or macOS app from one plain "
            "instruction. Returns run_id, outcome (success, failure, impossible, aborted, error), "
            "a one-line summary and any failed checks. Pass assertions to have the outcome "
            "verified. Reports each step as progress. With wait=false it returns at once; then "
            "poll get_trace and use stop_run. Actions the policy marks 'ask' are denied."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "instruction": {"type": "string", "description": "What to do, in plain words."},
                "target": _TARGET,
                "start_url": {"type": "string", "description": "Browser: open this page first."},
                "policy": {"type": "string", "description": "Path to a policy file (C-8)."},
                "model": {"type": "string", "description": "Planner as provider:model."},
                "budget": {
                    "type": "object",
                    "properties": {
                        "max_steps": {"type": "integer", "minimum": 1, "default": 60},
                        "max_minutes": {"type": "number", "exclusiveMinimum": 0, "default": 10},
                        "max_cost_usd": {"type": "number", "exclusiveMinimum": 0, "default": 1},
                    },
                    "additionalProperties": False,
                },
                "assertions": {"type": "array", "items": _ASSERTION},
                "wait": {"type": "boolean", "default": True},
            },
            "required": ["instruction"],
            "additionalProperties": False,
        },
        "annotations": {"destructiveHint": True, "openWorldHint": True},
    },
    {
        "name": "observe",
        "title": "Observe the screen",
        "description": (
            "Read the current screen without changing it: a frame reference plus a readback. "
            "kind text gives visible text; accessibility and dom give a compact element tree "
            "with bounds in frame pixels; frame gives only the reference. The image is returned "
            "only with include_image=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": _TARGET,
                "kind": {
                    "type": "string",
                    "enum": ["text", "accessibility", "dom", "frame"],
                    "default": "text",
                },
                "query": {
                    "type": "object",
                    "description": "Filter: role, name, selector (dom) or text.",
                    "properties": {
                        "role": {"type": "string"},
                        "name": {"type": "string"},
                        "selector": {"type": "string"},
                        "text": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500, "default": 80},
                "include_image": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "act",
        "title": "Run commands",
        "description": (
            'Run C-2 commands in order as one batch, e.g. [{"type": "click", "args": '
            '{"x": 560, "y": 150, "button": "left", "count": 1}}, {"type": "text", '
            '"args": {"text": "hello"}}]. Coordinates are frame pixels of the latest frame '
            "(see observe). Each command passes the policy gate first; a failure skips the rest."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": _TARGET,
                "commands": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {
                                "type": "string",
                                "enum": [
                                    "move",
                                    "click",
                                    "drag",
                                    "scroll",
                                    "text",
                                    "press",
                                    "hold",
                                    "release",
                                    "launch",
                                    "wait",
                                    "inspect",
                                ],
                            },
                            "args": {"type": "object"},
                        },
                        "required": ["type", "args"],
                    },
                },
            },
            "required": ["commands"],
            "additionalProperties": False,
        },
        "annotations": {"destructiveHint": True, "openWorldHint": True},
    },
    {
        "name": "assert_state",
        "title": "Check the screen",
        "description": "Check one assertion against the current state; returns pass, fail or "
        "unknown with evidence. Never acts.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": _TARGET, "assertion": _ASSERTION},
            "required": ["assertion"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
    {
        "name": "stop_run",
        "title": "Stop a run",
        "description": "Stop a run started with run_task and return its final outcome.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "annotations": {"destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_trace",
        "title": "Read a run's trace",
        "description": (
            "A run's trace (C-7) as JSON lines plus a summary: commands, results, model calls, "
            "approvals and checks. Redacted by default (typed text as a length). run_id is an "
            "id, a unique id prefix, or 'last' for the newest run. Large traces are cut to the "
            "newest max_rows rows."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "redacted": {"type": "boolean", "default": True},
                "kinds": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "run",
                            "instruction",
                            "frame",
                            "model_call",
                            "command",
                            "result",
                            "approval",
                            "check",
                            "event",
                        ],
                    },
                },
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200},
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "annotations": _READ_ONLY,
    },
)
