"""The drawing phase: explore, compose, then draw layer by layer (A-6.11, ADR-0021).

The loop runs it once, before the first planner turn, when the instruction asks for a picture
(draw, sketch, illustrate, paint, diagram) on a screen app. The planner then sees the result
and the phase's summary and finishes (or fixes what is missing).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

from anydive.chain.runner import Actuator
from anydive.draw.calls import ToolCaller
from anydive.draw.card import Box, Card
from anydive.draw.compose import Composer, Scene
from anydive.draw.execute import Drawer, LayerChecker, LayerReport
from anydive.draw.explore import Explorer
from anydive.draw.ui import DrawError, Hands, Tally
from anydive.judge.calls import JudgeCall

__all__ = ["DrawReport", "DrawRunner", "wants_drawing"]

log = logging.getLogger(__name__)

_CREATIVE: Final = re.compile(
    r"\b(draw|drawing|sketch|illustrat\w*|paint|doodle|diagram)\b", re.IGNORECASE
)


def wants_drawing(instruction: str) -> bool:
    """Whether the instruction asks for a picture to be made."""
    return bool(_CREATIVE.search(instruction))


@dataclass(slots=True)
class DrawReport:
    """How the drawing phase went."""

    card: Card | None = None
    scene: Scene | None = None
    layers: list[LayerReport] = field(default_factory=list)
    tally: Tally = field(default_factory=Tally)
    seconds: float = 0.0
    explore_tests: dict[str, str] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)
    error: str = ""
    #: The composer's output when it gave nothing drawable, for diagnosis.
    raw_scene: Mapping[str, Any] | None = None
    #: Whether explore's test shapes were undone (None: none were drawn).
    clean: bool | None = None
    #: Where explore drew its test shapes.
    scratch: Box | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "card": self.card.to_json() if self.card else None,
            "scene": _scene_json(self.scene) if self.scene else None,
            "layers": [
                {
                    "name": r.name,
                    "elements": r.elements,
                    "ok": r.ok,
                    "repaired": r.repaired,
                    "errors": r.errors,
                    "checks": r.checks,
                }
                for r in self.layers
            ],
            "commands": {
                "sent": self.tally.sent,
                "succeeded": self.tally.succeeded,
                "stale_retried": self.tally.stale,
                "failed": self.tally.failed,
            },
            "seconds": round(self.seconds, 2),
            "explore_tests": self.explore_tests,
            "dropped": self.dropped,
            "error": self.error,
            "raw_scene": self.raw_scene,
            "clean": self.clean,
        }

    @property
    def drew(self) -> bool:
        return self.scene is not None and bool(self.layers)

    def note(self) -> str:
        """A summary for the planner's next turn: what is on the canvas and why."""
        if self.card is None:
            tests = "; ".join(f"{k}: {v}" for k, v in self.explore_tests.items())
            parts = [
                f"Drawing phase: explore failed ({self.error or 'no usable tools'}), so nothing "
                "was drawn for the task. Draw it yourself, step by step."
            ]
            if tests:
                parts.append(f"Its test shapes: {tests}.")
            parts.append(self._cleanup())
            if any(_misplaced(v) for v in self.explore_tests.values()):
                parts.append(
                    "Test shapes that came out elsewhere or not at all suggest that clicks and "
                    "drags may not land where they are aimed: check each action on the next "
                    "screenshot before relying on it."
                )
            return " ".join(p for p in parts if p)
        if self.scene is None:
            return (
                f"Drawing phase: no scene was composed ({self.error or 'no plan'}); nothing was "
                f"drawn for the task. {self._cleanup()}"
            ).strip()
        parts = [
            f"Drawing phase done: {self.scene.size} elements in {len(self.layers)} layers "
            f"titled {self.scene.title!r} were drawn from a composed plan."
        ]
        if self.error:
            parts.append(f"It stopped early: {self.error}. Later layers were not drawn.")
        for layer in self.layers:
            state = {True: "ok", False: "NOT ok", None: "unchecked"}[layer.ok]
            last = layer.checks[-1] if layer.checks else ""
            parts.append(f"Layer {layer.name}: {state}" + (f" ({last})" if last else ""))
        parts.append(
            "Look at the screen. If the picture answers the request, finish with done; "
            "otherwise fix only what is missing, then finish."
        )
        return " ".join(parts)

    def _cleanup(self) -> str:
        if self.clean is None:
            return ""
        if self.clean:
            return "Its test shapes were undone: the canvas is as it was before."
        where = ""
        if self.scratch is not None:
            x0, y0, x1, y1 = self.scratch
            where = f" around x {x0}-{x1}, y {y0}-{y1}"
        return (
            f"Its test shapes (red outlines, blue fill, the text 'Ab'){where} could not all be "
            "undone. Compare with the screen before you start and remove only those marks "
            "first (undo with the keyboard, or select them and delete); keep anything else."
        )


def _misplaced(result: str) -> bool:
    return result != "ok" and not result.startswith("failed")


class DrawRunner:
    """Explores the app, composes the scene and draws it."""

    def __init__(
        self,
        caller: ToolCaller,
        *,
        checker: ToolCaller | None = None,
        repairs: int = 1,
        compose_effort: str = "high",
        save_dir: Path | None = None,
    ) -> None:
        self._caller = caller
        self._checker = checker or caller
        self._repairs = repairs
        self._effort = compose_effort
        #: Where the card and the scene are written as JSON, when set (run directory).
        self._save = save_dir
        self.last: DrawReport | None = None

    def drain_model_calls(self) -> list[JudgeCall]:
        calls = self._caller.drain_model_calls()
        if self._checker is not self._caller:
            calls += self._checker.drain_model_calls()
        return calls

    def wants(self, instruction: str) -> bool:
        return wants_drawing(instruction)

    async def run(self, instruction: str, io: Actuator, *, app: str = "") -> DrawReport:
        started = time.monotonic()
        hands = Hands(io)
        report = DrawReport(tally=hands.tally)
        self.last = report
        try:
            explorer = Explorer(self._caller, hands, app=app)
            report.card = await explorer.explore()
            report.explore_tests = dict(explorer.log.tests)
            report.clean, report.scratch = explorer.log.clean, explorer.log.scratch
            if report.card is None or not report.card.usable_tools():
                report.error = "; ".join(explorer.log.errors) or "no tool passed its test"
                report.card = None
                return report
            composer = Composer(self._caller, effort=self._effort)
            report.scene = await composer.compose(instruction, report.card)
            report.dropped = composer.dropped
            if report.scene is None:
                report.error = "the scene call gave no drawable elements"
                report.raw_scene = composer.raw
            if report.scene is None:
                return report
            drawer = Drawer(report.card, hands)
            report.layers = await drawer.scene(
                report.scene, LayerChecker(self._checker), repairs=self._repairs
            )
        except DrawError as exc:
            report.error = str(exc)
            log.warning("drawing phase stopped: %s", exc)
        finally:
            report.seconds = time.monotonic() - started
            self._write(report)
        return report

    def _write(self, report: DrawReport) -> None:
        if self._save is None:
            return
        try:
            self._save.mkdir(parents=True, exist_ok=True)
            (self._save / "draw.json").write_text(json.dumps(report.to_json(), indent=1))
        except OSError as exc:
            log.warning("could not write the drawing report: %s", exc)


def _scene_json(scene: Scene) -> dict[str, Any]:
    return {
        "title": scene.title,
        "layers": [
            {"name": layer.name, "elements": [asdict(e) for e in layer.elements]}
            for layer in scene.layers
        ],
    }


def layer_lines(layers: Sequence[LayerReport]) -> list[str]:
    """One line per layer, for logs."""
    return [
        f"{r.name}: {r.elements} elements, ok={r.ok}, repaired={r.repaired}, errors={len(r.errors)}"
        for r in layers
    ]
