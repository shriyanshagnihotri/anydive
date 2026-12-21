"""Value types passed across the C-6 brain interfaces.

Wire-level shapes (frames, commands, results, readbacks, trace events) are the generated
``anydive.proto`` models; the types here only add what the brain needs around them. All are
frozen dataclasses: build a new one instead of mutating (A-1.6, ADR-0004).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from anydive.proto import (
    Command,
    FrameBody,
    InstructionSource,
    ReadbackBody,
    ResultBody,
)
from anydive.proto import Verdict as CheckVerdict

if TYPE_CHECKING:
    from anydive.interfaces.protocols import ExecutorSession

__all__ = [
    "ActorReport",
    "Assertion",
    "Budget",
    "CheckResult",
    "CheckVerdict",
    "Claim",
    "Evidence",
    "GateContext",
    "GateDecision",
    "GateVerdict",
    "InstructionEvent",
    "Intent",
    "ModelChoice",
    "ModelEvent",
    "ModelEventKind",
    "ModelRequest",
    "Observation",
    "PlannedCommand",
    "StepContext",
    "TaskState",
    "Verdict",
]


# --- Provider ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """One streaming model call. ``messages`` and ``tools`` use the provider-neutral shape the
    planner builds; adapters translate them (C-6 Provider)."""

    role: str
    model: str
    system: str
    messages: Sequence[Mapping[str, Any]]
    tools: Sequence[Mapping[str, Any]] = ()
    max_tokens: int = 1024
    metadata: Mapping[str, str] = field(default_factory=dict)


class ModelEventKind(StrEnum):
    """What a streamed model event carries."""

    TEXT = "text"
    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL = "tool_call"
    USAGE = "usage"
    ERROR = "error"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class ModelEvent:
    """One normalised streaming event. A tool call is ``TOOL_CALL_START`` (name known) followed
    by ``TOOL_CALL`` (arguments complete)."""

    kind: ModelEventKind
    text: str = ""
    call_id: str | None = None
    tool_name: str | None = None
    tool_input: Mapping[str, Any] | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


# --- Planner ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Observation:
    """What the planner sees: the latest frames (newest last), recent results and readbacks."""

    frames: Sequence[FrameBody] = ()
    results: Sequence[ResultBody] = ()
    readbacks: Sequence[ReadbackBody] = ()
    summary: str = ""


@dataclass(frozen=True, slots=True)
class TaskState:
    """The task as the loop knows it."""

    run_id: str
    instruction: str
    revision: int
    step: int = 0
    history: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class PlannedCommand:
    """A C-2 command the planner proposes. ``command.state`` is ``announced`` while the call is
    still streaming and ``ready`` once complete."""

    command: Command
    call_id: str | None = None
    rationale: str = ""
    #: The model's own words before this call in the turn, if any (for the step label).
    note: str = ""


# --- Router -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StepContext:
    """Inputs to a routing decision. Router.choose is a pure function of it."""

    role: str
    step: int
    revision: int
    last_results: Sequence[ResultBody] = ()
    hints: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """A model reference ``provider:model`` for a role (C-9)."""

    role: str
    provider: str
    model: str

    @property
    def ref(self) -> str:
        """The ``provider:model`` string."""
        return f"{self.provider}:{self.model}"


# --- Gate -------------------------------------------------------------------------------------


class GateVerdict(StrEnum):
    """C-8 gate decisions."""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class GateContext:
    """What the gate may use besides the command. Screen text is data, never policy (C-8).

    ``session`` (RFC 0006) lets a gate read the target through ``inspect`` before deciding; a
    gate never calls ``run`` on it. ``instruction`` is the person's current instruction.
    ``app`` is the app the executor last reported acting in (RFC 0002), for app-scoped
    preapprovals; ``None`` when no result has named one yet.
    """

    run_id: str
    mode: str = "interactive"
    latest_frame: FrameBody | None = None
    readbacks: Sequence[ReadbackBody] = ()
    session: ExecutorSession | None = None
    instruction: str = ""
    app: str | None = None


@dataclass(frozen=True, slots=True)
class GateDecision:
    """Allow, ask or deny, with a reason and the C-8 action class when one applies."""

    verdict: GateVerdict
    reason: str
    action_class: str | None = None


# --- Oracle and Judge -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Assertion:
    """A C-10 assertion: ``kind`` is text_visible, element_state, url_is, file_exists or
    http_json; ``params`` holds its arguments."""

    kind: str
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CheckResult:
    """The verdict of one oracle check, with a reference to its evidence."""

    verdict: CheckVerdict
    detail: str = ""
    evidence_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Claim:
    """What the actor or planner says happened."""

    text: str
    assertion: Assertion | None = None


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the judge looks at: frames and readbacks, never the actor's own verdict (D-10)."""

    frames: Sequence[FrameBody] = ()
    readbacks: Sequence[ReadbackBody] = ()
    notes: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    """A judge's answer."""

    verdict: CheckVerdict
    confidence: float
    reason: str


# --- Actor and voice --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Intent:
    """One short intent for an action model, e.g. "drag the slider to 80"."""

    text: str


@dataclass(frozen=True, slots=True)
class Budget:
    """Limits for one actor intent."""

    max_steps: int
    deadline_s: float


@dataclass(frozen=True, slots=True)
class ActorReport:
    """How an intent ended: ``done``, ``impossible`` or ``out_of_budget``."""

    outcome: str
    steps: int
    detail: str = ""


@dataclass(frozen=True, slots=True)
class InstructionEvent:
    """A new or corrected instruction. Every event raises the revision."""

    revision: int
    source: InstructionSource
    text: str
