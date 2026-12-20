"""A-6.11 drawing phase: capability card, explore, compose, layered drawing (ADR-0021)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn
from a5_planner_helpers import frame as make_frame

from anydive.draw import (
    Card,
    Composer,
    Drawer,
    DrawError,
    DrawReport,
    DrawRunner,
    Element,
    Explorer,
    Hands,
    Layer,
    LayerChecker,
    Scene,
    Step,
    Tally,
    ToolCaller,
    ToolMacro,
    parse_scene,
    wants_drawing,
)
from anydive.draw.card import parse_box, parse_steps
from anydive.draw.explore import avoid, probe_shapes
from anydive.loop import AgentLoop, Budgets, LoopTimings
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.steps import StepPlanner
from anydive.proto import (
    CaptureOptions,
    CommandType,
    FrameBody,
    ImageFormat,
    InspectArgs,
    ReadbackBody,
    ResultBody,
    ResultErrorCode,
    ResultStatus,
)

MODEL = "claude-sonnet-5-5"


def node(role: str, name: str, x: int, y: int, w: int = 30, h: int = 30) -> dict[str, Any]:
    return {"role": role, "name": name, "bounds": {"x": x, "y": y, "width": w, "height": h}}


class FakeApp:
    """A drawing app behind the chain ``Actuator``: a toolbar, a style panel that shows while
    a tool is active, and colour popups with a hex field. Every command changes the frame."""

    def __init__(
        self,
        *,
        stale: int = 0,
        fail: Callable[[CommandType, dict[str, Any]], bool] | None = None,
    ) -> None:
        self.acts: list[tuple[CommandType, dict[str, Any], str | None]] = []
        self.tool = ""
        self.popup = ""
        self.n = 1
        self.frame = make_frame("f1", "h0")
        self.history = 0
        self._stale, self._fail = stale, fail

    # --- the app ----------------------------------------------------------------------------

    def nodes(self) -> list[dict[str, Any]]:
        out = [
            node("button", "Rectangle", 500, 20),
            node("button", "Line", 540, 20),
            node("button", "Undo", 20, 760),
        ]
        if self.tool:
            out += [
                node("button", "Stroke", 180, 110),
                node("button", "Background", 180, 170),
                node("radio", "Sharp", 30, 440),
                node("radio", "Round", 70, 440),
            ]
        if self.popup:
            out.append(node("textbox", self.popup, 300, 400, 80, 24))
        return out

    def _apply(self, ctype: CommandType, args: dict[str, Any]) -> None:
        if ctype is CommandType.PRESS:
            key = args["keys"][-1]
            self.tool = {"r": "rectangle", "l": "line", "Escape": ""}.get(key, self.tool)
            if key == "Escape":
                self.popup = ""
        elif ctype is CommandType.CLICK:
            hit = [
                n
                for n in self.nodes()
                if n["bounds"]["x"] <= args["x"] < n["bounds"]["x"] + n["bounds"]["width"]
                and n["bounds"]["y"] <= args["y"] < n["bounds"]["y"] + n["bounds"]["height"]
            ]
            top = hit[-1] if hit else None  # the last node drawn is on top
            name = top["name"] if top else ""
            if top and top["role"] == "button" and name in ("Stroke", "Background"):
                self.popup = "" if self.popup == name else name
            elif name == "Undo":
                self.history = max(0, self.history - 1)
            elif not hit and self.tool:
                self.history += 1
        elif ctype is CommandType.DRAG and self.tool:
            self.history += 1

    # --- Actuator ---------------------------------------------------------------------------

    def latest_frame(self) -> FrameBody | None:
        return self.frame

    def scale(self, frame: FrameBody) -> float:
        return 1.0

    async def inspect(self, args: InspectArgs, frame: FrameBody | None = None) -> ReadbackBody:
        nodes = self.nodes()
        if args.query is not None and args.query.name:
            nodes = [n for n in nodes if args.query.name.lower() in n["name"].lower()]
        return ReadbackBody(id="r", kind=args.kind, payload={"nodes": nodes}, truncated=False)

    async def act(
        self,
        ctype: CommandType,
        args: dict[str, Any],
        frame: FrameBody | None,
        note: str,
        *,
        secure: bool | None = None,
        batch: str | None = None,
    ) -> ResultBody:
        self.acts.append((ctype, args, batch))
        if self._stale and ctype in (CommandType.CLICK, CommandType.DRAG):
            self._stale -= 1
            return _rejected(ResultErrorCode.STALE_FRAME)
        if self._fail is not None and self._fail(ctype, args):
            return _rejected(ResultErrorCode.TARGET_ERROR)
        self._apply(ctype, args)
        self.n += 1
        self.frame = make_frame(f"f{self.n}", f"h{self.history}")
        return ResultBody(id="x", status=ResultStatus.SUCCEEDED, held_modifiers=[])

    async def wait_frame(self, after: FrameBody | None, within_s: float) -> None:
        return None

    def types(self) -> list[CommandType]:
        return [a[0] for a in self.acts]


def _rejected(code: ResultErrorCode) -> ResultBody:
    return ResultBody(id="x", status=ResultStatus.REJECTED, error_code=code, held_modifiers=[])


STROKE = [
    {"op": "click", "role": "button", "name": "Stroke"},
    {"op": "set", "role": "textbox", "name": "Stroke", "text": "$hex"},
    {"op": "click", "role": "button", "name": "Stroke"},
]
FILL = [
    {"op": "click", "role": "button", "name": "Background"},
    {"op": "set", "role": "textbox", "name": "Background", "text": "$hex"},
    {"op": "click", "role": "button", "name": "Background"},
]


def card(**kw: Any) -> Card:
    tools = {
        "polyline": ToolMacro(
            "polyline",
            (Step("press", keys=("l",)),),
            "points",
            (Step("press", keys=("Enter",)),),
            True,
        ),
        "rectangle": ToolMacro("rectangle", (Step("press", keys=("r",)),), "drag", (), True),
        "freehand": ToolMacro("freehand", (Step("press", keys=("p",)),), "path", (), True),
        "text": ToolMacro("text", (Step("press", keys=("t",)),), "click", (), False),
    }
    base: dict[str, Any] = {
        "app": "fake",
        "canvas": (240, 80, 1260, 740),
        "scratch": (840, 580, 1260, 740),
        "tools": tools,
        "styles": {
            "stroke": parse_steps(STROKE),
            "fill": parse_steps(FILL),
            "edges_sharp": parse_steps([{"op": "click", "role": "radio", "name": "Sharp"}]),
            "edges_round": parse_steps([{"op": "click", "role": "radio", "name": "Round"}]),
            "width_bold": parse_steps([{"op": "click", "role": "radio", "name": "Bold"}]),
        },
        "verified_styles": frozenset(
            {"stroke", "fill", "edges_sharp", "edges_round", "width_bold"}
        ),
        "undo": (Step("click", role="button", name="Undo"),),
    }
    base.update(kw)
    return Card(**base)


# --- card, parsing, geometry ------------------------------------------------------------------


def test_parse_steps_keeps_known_ops_and_drops_the_rest() -> None:
    raw = [
        {"op": "press", "keys": "l"},
        {"op": "click", "role": "button", "name": " Undo "},
        {"op": "set", "name": "Hex", "text": "$hex"},
        {"op": "type", "text": "hi"},
        {"op": "wait", "ms": 200},
        {"op": "wait", "ms": 99999},  # too long
        {"op": "click", "x": 3, "y": 4},  # coordinates are never accepted
        {"op": "draw"},  # not allowed here
        "junk",
    ]
    got = parse_steps(raw)
    assert [s.op for s in got] == ["press", "click", "set", "type", "wait"]
    assert got[0].keys == ("l",) and got[1].name == "Undo"
    assert parse_steps('[{"op": "press", "keys": ["Escape"]}]')[0].keys == ("Escape",)
    assert parse_steps("not json") == ()
    assert [s.op for s in parse_steps([{"op": "draw"}], allow_draw=True)] == ["draw"]


def test_parse_box_clamps_and_rejects_small_boxes() -> None:
    assert parse_box([100, 50, -20, 900], (0, 0, 1280, 800)) == (0, 50, 100, 800)
    assert parse_box([0, 0, 10, 10], (0, 0, 1280, 800)) is None
    assert parse_box("x", (0, 0, 1280, 800)) is None


def test_summary_lists_only_what_explore_proved() -> None:
    text = card().summary()
    assert "tool polyline" in text and "tool freehand" in text
    assert "tool text" not in text  # not verified
    assert "stroke, fill" in text and "edges_round" in text
    assert "x 240..1260" in text


def test_avoid_cuts_the_canvas_beside_panels_and_hints() -> None:
    canvas = (0, 60, 1280, 790)
    panel = (16, 75, 211, 690)
    hint = (420, 72, 860, 90)
    container = (0, 0, 1280, 800)
    assert avoid(canvas, [panel, container]) == (223, 60, 1280, 790)
    cut = avoid(canvas, [panel, hint])
    assert cut[0] == 223 and cut[1] == 102
    assert avoid(canvas, []) == canvas


def test_probe_shapes_fit_the_scratch_box() -> None:
    shapes = probe_shapes((800, 600, 1200, 760), ["polyline", "freehand", "rectangle", "text"])
    assert [s.kind for s in shapes] == ["polyline", "freehand", "rectangle", "text"]
    for s in shapes:
        assert all(800 <= x <= 1200 and 600 <= y <= 760 for x, y in s.points)
    assert shapes[0].points[0] == shapes[0].points[-1]  # a closed triangle
    assert shapes[3].text == "Ab"


def test_wants_drawing() -> None:
    assert wants_drawing("Draw a detailed landscape with a house")
    assert wants_drawing("sketch a cat") and wants_drawing("make a diagram of the flow")
    assert not wants_drawing("open the drawer settings and save")


def test_parse_scene_keeps_what_the_card_can_draw() -> None:
    found = {
        "title": "Hills",
        "layers": [
            {
                "name": "back",
                "elements": [
                    {
                        "id": "sky",
                        "tool": "rectangle",
                        "points": [[0, 0], [2000, 300], [5, 5]],
                        "stroke": "#AABBCC",
                        "fill": "aabbcc",
                    },
                    {
                        "id": "hill",
                        "tool": "polyline",
                        "points": [[0, 500], [500, 300], [2000, 500]],
                        "closed": True,
                        "fill": "#00ff00",
                        "options": ["edges_round", "nope_x"],
                    },
                    {
                        "id": "line",
                        "tool": "polyline",
                        "points": [[300, 600], [300, 600], [400, 600]],
                        "fill": "#00ff00",
                    },
                    {"id": "t", "tool": "text", "points": [[300, 100]], "text": "Title"},
                    {"id": "x", "tool": "spray", "points": [[1, 1], [2, 2]]},
                ],
            },
            {"name": "empty", "elements": "[]"},
            {
                "name": "json",
                "elements": '[{"id": "w", "tool": "freehand", '
                '"points": "[[300, 300], [320, 310]]", "fill": "#123456"}]',
            },
        ],
    }
    scene, dropped = parse_scene(found, card())
    assert [layer.name for layer in scene.layers] == ["back", "json"]
    sky, hill, line = scene.layers[0].elements
    assert sky.points == ((242, 82), (1258, 300)) and sky.stroke == "#aabbcc"
    assert hill.closed and hill.fill == "#00ff00" and hill.options == ("edges_round",)
    # a rounded outline swings past its points, so they are kept 30 px inside the area
    assert hill.points == ((270, 500), (500, 300), (1230, 500))
    ray = (
        parse_scene(
            {
                "layers": [
                    {
                        "name": "l",
                        "elements": [
                            {
                                "id": "r",
                                "tool": "polyline",
                                "points": [[600, 90], [600, 70]],
                                "options": ["edges_round"],
                            }
                        ],
                    }
                ]
            },
            card(),
        )[0]
        .layers[0]
        .elements[0]
    )
    assert ray.points == ((600, 90), (600, 82))  # an open line is not moved inward
    assert line.fill is None and line.points == ((300, 600), (400, 600))  # duplicate dropped
    assert scene.layers[1].elements[0].fill is None  # freehand strokes are not filled
    assert any("spray" in d for d in dropped) and any("t:" in d for d in dropped)
    assert scene.size == 4


# --- hands --------------------------------------------------------------------------------------


async def test_find_waits_for_a_popup_and_never_takes_another_role() -> None:
    app = FakeApp()
    hands = Hands(app)
    app.tool = "rectangle"
    with pytest.raises(DrawError):
        await hands.find("textbox", "Stroke", within_s=0.15)  # the button does not stand in
    app.popup = "Stroke"
    got = await hands.find("textbox", "Stroke")
    assert got.role == "textbox"


async def test_set_selects_the_field_text_then_types() -> None:
    app = FakeApp()
    app.tool = "rectangle"
    hands = Hands(app)
    await hands.run(parse_steps(STROKE), values={"hex": "e03131"})
    clicks = [a for a in app.acts if a[0] is CommandType.CLICK]
    assert clicks[1][1]["count"] == 3
    assert (CommandType.TEXT, {"text": "e03131"}, None) in app.acts
    assert app.popup == ""  # the macro closed its popup


async def test_stale_pointer_commands_are_sent_again_in_a_new_batch() -> None:
    app = FakeApp(stale=1)
    hands = Hands(app)
    hands.begin("e1")
    await hands.click(400, 400)
    hands.end()
    assert hands.tally.sent == 2 and hands.tally.succeeded == 1 and hands.tally.stale == 1
    assert app.acts[0][2] == "e1-1" and app.acts[1][2] == "e1-2"


async def test_failed_command_raises() -> None:
    app = FakeApp(fail=lambda t, a: t is CommandType.PRESS)
    with pytest.raises(DrawError):
        await Hands(app).press(["r"])


async def test_undo_to_stops_at_the_baseline_frame() -> None:
    app = FakeApp()
    hands = Hands(app)
    app.history = 3
    app.frame = make_frame("fx", "h3")
    sent = await hands.undo_to("h1", card().undo, cap=10)
    assert sent == 2 and app.history == 1


# --- drawer -----------------------------------------------------------------------------------


def el(eid: str, tool: str, points: tuple[tuple[int, int], ...], **kw: Any) -> Element:
    return Element(id=eid, what=eid, tool=tool, points=points, **kw)


async def test_drawer_sets_only_changed_styles_and_closes_polylines() -> None:
    app = FakeApp()
    drawer = Drawer(card(), Hands(app))
    tri = ((300, 500), (400, 300), (500, 500))
    await drawer.element(
        el(
            "a",
            "polyline",
            tri,
            stroke="#111111",
            fill="#222222",
            closed=True,
            options=("edges_sharp",),
        )
    )
    first = len(app.acts)
    texts = [a[1]["text"] for a in app.acts if a[0] is CommandType.TEXT]
    assert texts == ["111111", "222222"]
    points = [a[1] for a in app.acts if a[0] is CommandType.CLICK and a[1]["y"] >= 300]
    assert [(p["x"], p["y"]) for p in points][-4:] == [*tri, tri[0]]
    assert {a[2] for a in app.acts} == {"a-1"}  # one batch per element
    await drawer.element(
        el(
            "b",
            "rectangle",
            ((300, 300), (400, 400)),
            stroke="#111111",
            fill="#222222",
            options=("edges_sharp",),
        )
    )
    later = app.types()[first:]
    assert CommandType.TEXT not in later  # same colours, same option: nothing set again
    assert CommandType.DRAG in later


async def test_drawer_skips_an_option_the_tool_lacks_and_strokes_freehand() -> None:
    app = FakeApp()
    drawer = Drawer(card(), Hands(app))
    wave = ((300, 300), (320, 320), (340, 300), (360, 320))
    await drawer.element(el("w", "freehand", wave, options=("width_bold",)))
    assert drawer.skipped and "width_bold" in drawer.skipped[0]
    drag = next(a[1] for a in app.acts if a[0] is CommandType.DRAG)
    assert drag["from"] == {"x": 300, "y": 300} and drag["to"] == {"x": 360, "y": 320}
    assert [p["x"] for p in drag["path"]] == [320, 340] and drag["duration_ms"] >= 250


class Checker:
    def __init__(self, *verdicts: Any) -> None:
        self.verdicts = list(verdicts)
        self.seen: list[str] = []

    async def check(self, hands: Hands, layer: Layer, before: FrameBody | None) -> Any:
        self.seen.append(layer.name)
        return self.verdicts.pop(0)


async def test_scene_redraws_only_missing_elements_once() -> None:
    from anydive.draw.execute import Verdict

    app = FakeApp()
    drawer = Drawer(card(), Hands(app))
    layer = Layer(
        "back",
        (
            el("a", "rectangle", ((300, 300), (400, 400))),
            el("b", "rectangle", ((500, 300), (600, 400))),
        ),
    )
    checker = Checker(Verdict(False, missing=("b",)), Verdict(True))
    reports = await drawer.scene(Scene("t", (layer,)), checker, repairs=1)  # type: ignore[arg-type]
    drags = [a[1] for a in app.acts if a[0] is CommandType.DRAG]
    assert [d["from"]["x"] for d in drags] == [300, 500, 500]
    assert reports[0].repaired and reports[0].ok is True
    # wrong elements are reported, not undone (no undo click)
    app2 = FakeApp()
    drawer2 = Drawer(card(), Hands(app2))
    checker2 = Checker(Verdict(False, wrong=("a",), detail="wrong: a"))
    reports2 = await drawer2.scene(Scene("t", (layer,)), checker2)  # type: ignore[arg-type]
    assert reports2[0].ok is False and len([a for a in app2.types() if a is CommandType.DRAG]) == 2


async def test_drawer_reports_an_element_that_fails_and_goes_on() -> None:
    app = FakeApp(fail=lambda t, a: t is CommandType.DRAG and a["from"]["x"] == 300)
    drawer = Drawer(card(), Hands(app))
    layer = Layer(
        "l",
        (
            el("a", "rectangle", ((300, 300), (400, 400))),
            el("b", "rectangle", ((500, 300), (600, 400))),
        ),
    )
    reports = await drawer.scene(Scene("t", (layer,)), None)
    assert len(reports[0].errors) == 1 and "a" in reports[0].errors[0]
    assert sum(1 for a in app.types() if a is CommandType.DRAG) == 2


# --- model calls ------------------------------------------------------------------------------


def tool_plan() -> list[Any]:
    plan = {
        "tools": {
            "polyline": {
                "activate": [{"op": "press", "keys": ["l"]}],
                "gesture": "points",
                "finish": [{"op": "press", "keys": ["Enter"]}],
            },
            "rectangle": {"activate": [{"op": "press", "keys": ["r"]}], "gesture": "drag"},
            "ellipse": {"activate": [], "gesture": "drag"},  # no activation: dropped
            "spray": {"activate": [{"op": "press", "keys": ["s"]}], "gesture": "drag"},
        },
        "undo": [{"op": "click", "role": "button", "name": "Undo"}],
        "reset": [{"op": "press", "keys": ["Escape"]}],
        "canvas": [0, 60, 1280, 790],
    }
    return turn(("t1", "tool_plan", plan))


def style_peek() -> list[Any]:
    return turn(("s1", "style_plan", {"peek": [{"role": "button", "name": "Stroke"}]}))


def style_plan() -> list[Any]:
    options = '[{"edges_round": [{"op": "click", "role": "radio", "name": "Round"}]}]'
    plan = {"stroke": STROKE, "fill": FILL, "options": options, "canvas": [0, 60, 1280, 790]}
    return turn(("s2", "style_plan", plan))


def checks(polyline_ok: bool = True) -> list[Any]:
    tests = [
        {"id": "polyline", "appeared": polyline_ok, "colours": True},
        {"id": "rectangle", "appeared": True, "colours": True},
    ]
    return turn(("c1", "checks", {"tests": tests, "stuck": "none"}))


async def test_explore_builds_a_card_from_proven_macros_only() -> None:
    provider = ScriptedProvider(tool_plan(), style_peek(), style_plan(), checks(False))
    app = FakeApp()
    explorer = Explorer(ToolCaller(provider, MODEL), Hands(app))
    got = await explorer.explore()
    assert got is not None
    assert got.usable_tools() == ["rectangle"]  # the polyline test did not show
    assert set(got.tools) == {"polyline", "rectangle"}
    assert {"stroke", "fill", "edges_round"} <= got.verified_styles
    assert got.canvas[0] >= 200  # cut beside the style panel the tool showed
    assert explorer.log.calls == 4 and explorer.log.tests["rectangle"] == "ok"
    peek = str(provider.requests[2].messages)
    assert "textbox 'Stroke'" in peek and "again closes it" in peek
    check = provider.requests[3].messages[0]["content"]
    assert sum(1 for b in check if b.get("type") == "image") == 2  # before and after
    assert app.history == 0  # the tests were undone


async def test_explore_without_a_plan_gives_no_card() -> None:
    explorer = Explorer(ToolCaller(ScriptedProvider([]), MODEL), Hands(FakeApp()))
    assert await explorer.explore() is None


def scene_call() -> list[Any]:
    scene = {
        "title": "Valley",
        "layers": [
            {
                "name": "back",
                "elements": [
                    {
                        "id": "hill",
                        "tool": "polyline",
                        "points": [[300, 500], [500, 300], [700, 500]],
                        "closed": True,
                        "stroke": "#225522",
                        "fill": "#33aa33",
                        "options": ["edges_round"],
                    },
                ],
            },
            {
                "name": "house",
                "elements": [
                    {
                        "id": "wall",
                        "tool": "rectangle",
                        "points": [[600, 400], [700, 480]],
                        "stroke": "#000000",
                        "fill": "#eeddaa",
                    },
                ],
            },
        ],
    }
    return turn(("p1", "scene", scene))


def layer_ok() -> list[Any]:
    return turn(("l1", "layer_check", {"missing": [], "wrong": [], "stray": "none"}))


async def test_draw_runner_explores_composes_and_draws(tmp_path: Any) -> None:
    provider = ScriptedProvider(
        tool_plan(), style_peek(), style_plan(), checks(), scene_call(), layer_ok(), layer_ok()
    )
    runner = DrawRunner(ToolCaller(provider, MODEL), save_dir=tmp_path)
    app = FakeApp()
    report = await runner.run("Draw a valley with a house", app)
    assert report.drew and report.error == ""
    assert [r.ok for r in report.layers] == [True, True]
    compose = provider.requests[4]
    assert compose.metadata["effort"] == "high" and compose.max_tokens >= 16000
    assert "tool polyline" in str(compose.messages) and "Draw a valley" in str(compose.messages)
    note = report.note()
    assert "2 elements in 2 layers" in note and "finish with done" in note
    assert (tmp_path / "draw.json").exists()
    assert len(runner.drain_model_calls()) == 7
    assert report.tally.success_rate == 1.0


async def test_composer_retries_once_with_medium_effort() -> None:
    provider = ScriptedProvider(
        turn(("p0", "scene", {"title": "x", "layers": "oops"})), scene_call()
    )
    composer = Composer(ToolCaller(provider, MODEL))
    scene = await composer.compose("draw", card())
    assert scene is not None and scene.size == 2
    assert [r.metadata["effort"] for r in provider.requests] == ["high", "medium"]


async def test_draw_runner_reports_a_failed_explore() -> None:
    runner = DrawRunner(ToolCaller(ScriptedProvider([]), MODEL))
    report = await runner.run("draw a cat", FakeApp())
    assert not report.drew and report.card is None
    assert "explore failed" in report.note()


async def test_layer_checker_parses_the_verdict() -> None:
    provider = ScriptedProvider(
        turn(("l1", "layer_check", {"missing": ["a", "zz"], "wrong": ["a", "b"], "stray": "no"}))
    )
    layer = Layer(
        "l", (el("a", "rectangle", ((1, 1), (2, 2))), el("b", "rectangle", ((1, 1), (2, 2))))
    )
    verdict = await LayerChecker(ToolCaller(provider, MODEL)).check(Hands(FakeApp()), layer, None)
    assert verdict.ok is False and verdict.missing == ("a",) and verdict.wrong == ("b",)
    assert not verdict.stray
    assert provider.requests[0].role == "judge"


# --- the loop's drawing phase ---------------------------------------------------------------


class FakeDrawer:
    """Stands in for :class:`DrawRunner`: two commands through the loop's actuator."""

    def __init__(self) -> None:
        self.runs: list[str] = []

    def wants(self, instruction: str) -> bool:
        return wants_drawing(instruction)

    async def run(self, instruction: str, io: Any) -> DrawReport:
        self.runs.append(instruction)
        frame = io.latest_frame()
        await io.act(CommandType.PRESS, {"keys": ["r"]}, None, "tool", batch="el-1")
        drag = {"from": {"x": 100, "y": 100}, "to": {"x": 300, "y": 200}}
        await io.act(CommandType.DRAG, drag, frame, "sky", batch="el-1")
        return DrawReport(tally=Tally(sent=2, succeeded=2))

    def drain_model_calls(self) -> list[Any]:
        return []


@pytest.fixture(scope="module")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-draw"))


async def run_loop(url: str, instruction: str, drawer: FakeDrawer) -> tuple[Any, ScriptedProvider]:
    finish = ("cf", "finish", {"outcome": "done", "reason": "drawn"})
    claude = ScriptedProvider(turn(finish))
    loop = AgentLoop(
        StepPlanner(claude, MODEL, target="browser"),
        lambda: ExecutorClient(
            url, CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
        ),
        budgets=Budgets(max_steps=4, max_minutes=1),
        timings=LoopTimings(settle_s=0.05, first_frame_s=5, result_s=5, takeover_quiet_s=0.3),
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        drawer=cast(Any, drawer),
    )
    outcome = await asyncio.wait_for(loop.run(instruction), 30)
    return outcome, claude


async def test_the_loop_draws_first_and_tells_the_planner(mock_bin: Path, tmp_path: Path) -> None:
    drawer = FakeDrawer()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, claude = await run_loop(url, "draw a landscape with a house", drawer)
    assert outcome.success
    assert drawer.runs == ["draw a landscape with a house"]
    first = str(claude.requests[0].messages)
    assert "Drawing phase" in first  # the report's note reached the planner


async def test_the_loop_skips_drawing_for_other_tasks(mock_bin: Path, tmp_path: Path) -> None:
    drawer = FakeDrawer()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await run_loop(url, "open the settings page", drawer)
    assert outcome.success and drawer.runs == []


class KeyUndoApp(FakeApp):
    """An app whose Undo button does not respond (a click that lands elsewhere, as in a headed
    browser on a HiDPI screen) while Ctrl+Z still undoes."""

    def __init__(self, *, keys: bool = True) -> None:
        super().__init__()
        self._keys = keys

    def _apply(self, ctype: CommandType, args: dict[str, Any]) -> None:
        before = self.history
        if ctype is CommandType.PRESS and args["keys"][-1] == "z":
            if self._keys:
                self.history = max(0, self.history - 1)
            return
        super()._apply(ctype, args)
        if ctype is CommandType.CLICK and self.history < before:
            self.history = before  # the Undo button missed


async def test_explore_undoes_its_tests_with_the_keyboard_when_the_undo_button_fails() -> None:
    provider = ScriptedProvider(tool_plan(), style_peek(), style_plan(), checks(False))
    app = KeyUndoApp()
    explorer = Explorer(ToolCaller(provider, MODEL), Hands(app))
    assert await explorer.explore() is not None
    assert app.history == 0 and explorer.log.clean is True
    assert any(t is CommandType.PRESS and a["keys"][-1] == "z" for t, a, _ in app.acts)


async def test_explore_reports_test_shapes_it_could_not_undo() -> None:
    provider = ScriptedProvider(tool_plan(), style_peek(), style_plan(), checks(False))
    app = KeyUndoApp(keys=False)
    explorer = Explorer(ToolCaller(provider, MODEL), Hands(app))
    await explorer.explore()
    assert app.history > 0 and explorer.log.clean is False
    assert explorer.log.scratch is not None


def test_a_failed_explore_tells_the_planner_what_is_left_on_the_canvas() -> None:
    dirty = DrawReport(
        explore_tests={"rectangle": "drawn elsewhere", "polyline": "nothing showed"},
        error="no tool passed its test",
        clean=False,
        scratch=(900, 500, 1200, 700),
    )
    note = dirty.note()
    assert "nothing was drawn" in note and "Draw it yourself" in note
    assert "could not all be undone" in note and "x 900-1200, y 500-700" in note
    assert "may not land where they are aimed" in note
    clean = DrawReport(explore_tests={"rectangle": "failed: no tool"}, clean=True).note()
    assert "canvas is as it was before" in clean and "aimed" not in clean
    assert "undone" not in DrawReport().note()  # no tests drawn, nothing to say


class BrokenDrawer(FakeDrawer):
    """Draws, then fails partway with an unexpected error."""

    def __init__(self) -> None:
        super().__init__()
        self.last = DrawReport(explore_tests={"rectangle": "ok"}, clean=False)

    async def run(self, instruction: str, io: Any) -> DrawReport:
        await super().run(instruction, io)
        raise ValueError("bad layer")


async def test_a_drawing_phase_that_fails_partway_hands_over_with_a_note(
    mock_bin: Path, tmp_path: Path
) -> None:
    drawer = BrokenDrawer()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, claude = await run_loop(url, "draw a landscape with a house", drawer)
    assert outcome.success  # the planner took over and finished
    first = str(claude.requests[0].messages)
    assert "Drawing phase failed (ValueError: bad layer)" in first
    assert "could not all be undone" in first
