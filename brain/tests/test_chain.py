"""A-6.8 fast executor: step parsing, DOM grounding, the chain runner and the model locator."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from a5_planner_helpers import ScriptedProvider, call, frame

from anydive.chain import ChainRunner, ChainTimings, Expect, ModelLocator, Step, parse_steps
from anydive.chain.ground import hit_names, label_matches, pick
from anydive.chain.steps import MAX_STEPS, PLAN_STEPS_TOOL, describe_steps
from anydive.interfaces import ModelEvent, ModelEventKind
from anydive.proto import (
    CommandType,
    FrameBody,
    InspectArgs,
    InspectKind,
    ReadbackBody,
    ResultBody,
    ResultErrorCode,
    ResultStatus,
)

QUICK = ChainTimings(check_s=0.05, poll_s=0.01, react_s=0.0)


def node(
    role: str,
    name: str,
    x: int,
    y: int,
    w: int = 100,
    h: int = 30,
    *,
    value: str | None = None,
    states: tuple[str, ...] = (),
    children: tuple[Mapping[str, Any], ...] = (),
) -> dict[str, Any]:
    n: dict[str, Any] = {
        "role": role,
        "name": name,
        "bounds": {"x": x, "y": y, "width": w, "height": h},
        "states": list(states),
        "children": list(children),
    }
    if value is not None:
        n["value"] = value
    return n


# --- parsing ----------------------------------------------------------------------------------


def test_parse_steps_reads_actions_and_expectations() -> None:
    steps = parse_steps(
        {
            "steps": [
                {"action": "type", "target": "Email", "text": "a@b.test"},
                {
                    "action": "click",
                    "target": "Next",
                    "role": "button",
                    "expect": {"text_visible": "Step 2"},
                },
                {"action": "press", "text": "Enter", "expect": {"url_contains": "/done"}},
                {"action": "click", "target": "Terms", "expect": {"checked": True}},
            ]
        }
    )
    assert isinstance(steps, list)
    assert [s.action for s in steps] == ["type", "click", "press", "click"]
    assert steps[1].expect == Expect(text_visible="Step 2")
    assert steps[2].expect == Expect(url_contains="/done")
    assert steps[3].expect == Expect(checked=True)
    assert "type 'a@b.test' into 'Email'" in describe_steps(steps)


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"steps": []},
        {"steps": [{"action": "drag", "target": "x"}]},
        {"steps": [{"action": "click"}]},
        {"steps": [{"action": "type", "target": "Email"}]},
        {
            "steps": [
                {"action": "click", "target": "x", "expect": {"text_visible": "a", "checked": True}}
            ]
        },
        {"steps": [{"action": "click", "target": f"b{i}"} for i in range(MAX_STEPS + 1)]},
    ],
)
def test_parse_steps_rejects_bad_input(raw: Mapping[str, Any]) -> None:
    assert isinstance(parse_steps(raw), str)


def test_parse_steps_takes_json_strings_and_obvious_aliases() -> None:
    steps = parse_steps(
        {
            "steps": json.dumps(
                [
                    {"action": "click", "label": "Next", "expect": '{"text_visible": "Step 2"}'},
                    {"action": "type", "name": "Email", "value": "a@b.test", "expect": ""},
                    {"action": "press", "key": "Enter", "expect": "Thanks"},
                ]
            )
        }
    )
    assert isinstance(steps, list)
    assert steps[0] == Step("click", "Next", expect=Expect(text_visible="Step 2"))
    assert steps[1] == Step("type", "Email", text="a@b.test")
    assert steps[2] == Step("press", text="Enter", expect=Expect(text_visible="Thanks"))
    error = parse_steps({"steps": [{"action": "click", "where": "x"}]})
    assert error == "step 1: click needs the control's label in target (got action, where)"


def test_plan_steps_tool_schema_names_the_tool() -> None:
    assert PLAN_STEPS_TOOL["name"] == "plan_steps"
    assert PLAN_STEPS_TOOL["input_schema"]["properties"]["steps"]["maxItems"] == MAX_STEPS


# --- grounding --------------------------------------------------------------------------------


def test_pick_prefers_exact_label_and_clickable_role() -> None:
    nodes = [node("generic", "Next steps", 0, 0), node("button", "Next", 10, 100)]
    found = pick(nodes, Step("click", "Next"))
    assert found.candidate is not None and found.candidate.role == "button"


def test_pick_prefers_fields_when_typing() -> None:
    nodes = [node("label", "Email", 0, 0), node("textbox", "Email", 0, 40)]
    found = pick(nodes, Step("type", "Email", text="x"))
    assert found.candidate is not None and found.candidate.role == "textbox"


def test_pick_keeps_the_innermost_of_nested_matches() -> None:
    link = node("link", "Add to wishlist", 20, 20, 80, 20)
    item = node("listitem", "Add to wishlist", 0, 0, 300, 60, children=(link,))
    found = pick([item], Step("click", "Add to wishlist", role="link"))
    assert found.candidate is not None and found.candidate.role == "link"


def test_pick_reports_ambiguity_and_near_resolves_it() -> None:
    nodes = [node("button", "Add", 500, 100), node("button", "Add", 500, 300)]
    step = Step("click", "Add", near="Oak Board")
    assert pick(nodes, step).reason == "ambiguous"
    near = [node("heading", "Oak Board", 100, 300)]
    found = pick(nodes, step, near)
    assert found.candidate is not None and found.candidate.y == 300


def test_pick_not_found_and_disabled_penalty() -> None:
    assert pick([node("button", "Save", 0, 0)], Step("click", "Cancel")).reason == "not_found"
    nodes = [node("button", "Save", 0, 0, states=("disabled",)), node("button", "Save", 0, 100)]
    found = pick(nodes, Step("click", "Save"))
    assert found.candidate is not None and found.candidate.y == 100


def test_hit_names_and_label_matches() -> None:
    nodes = [node("button", "Pay now", 0, 0, 100, 40), node("link", "Help", 200, 0)]
    names = hit_names(nodes, (50, 20))
    assert names == ["Pay now"]
    assert label_matches(names, "pay  NOW")
    assert not label_matches(names, "Help")


# --- runner -----------------------------------------------------------------------------------


class FakePage:
    """An Actuator over a DOM-like tree: inspect filters like the browser executor."""

    def __init__(
        self,
        nodes: list[dict[str, Any]],
        *,
        text: str = "",
        url: str = "http://app.test/",
        on_act: Callable[[FakePage, CommandType, dict[str, Any]], None] | None = None,
        fail: set[CommandType] | None = None,
    ) -> None:
        self.nodes, self.text, self.url = nodes, text, url
        self.acts: list[tuple[CommandType, dict[str, Any]]] = []
        self.secure: list[bool | None] = []
        self.frame = frame("f1")
        self._on_act, self._fail = on_act, fail or set()
        self._n = 1

    def latest_frame(self) -> FrameBody | None:
        return self.frame

    def scale(self, frame: FrameBody) -> float:
        return 1.0

    async def inspect(self, args: InspectArgs, frame: FrameBody | None = None) -> ReadbackBody:
        if args.kind is InspectKind.TEXT:
            want = args.query.text if args.query is not None else None
            text = self.text if want is None or want.lower() in self.text.lower() else ""
            return ReadbackBody(
                id="r", kind=args.kind, payload={"text": text}, truncated=False, url=self.url
            )
        out = self.nodes
        if args.query is not None and args.query.name:
            q, name = args.query, args.query.name.lower()
            out = [
                n
                for n in _walk(self.nodes)
                if name in n["name"].lower() and (q.role is None or n["role"] == q.role)
            ]
        if args.region is not None:
            r = args.region
            cx, cy = r.x + r.width // 2, r.y + r.height // 2
            out = [n for n in _walk(self.nodes) if _contains(n, (cx, cy))]
        return ReadbackBody(
            id="r", kind=args.kind, payload={"nodes": out}, truncated=False, url=self.url
        )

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
        self.acts.append((ctype, args))
        if ctype is CommandType.TEXT:
            self.secure.append(secure)
        if ctype in self._fail:
            return ResultBody(
                id="x",
                status=ResultStatus.REJECTED,
                error_code=ResultErrorCode.STALE_FRAME,
                held_modifiers=[],
            )
        if self._on_act is not None:
            self._on_act(self, ctype, args)
        self._n += 1
        self.frame = frame_n(self._n)
        return ResultBody(id="x", status=ResultStatus.SUCCEEDED, held_modifiers=[])

    async def wait_frame(self, after: FrameBody | None, within_s: float) -> None:
        return None


def frame_n(n: int) -> FrameBody:
    return frame(f"f{n}", f"h{n}")


def _walk(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for n in nodes:
        out.append(n)
        out += _walk(n.get("children") or [])
    return out


def _contains(n: Mapping[str, Any], p: tuple[int, int]) -> bool:
    b = n["bounds"]
    return bool(b["x"] <= p[0] < b["x"] + b["width"] and b["y"] <= p[1] < b["y"] + b["height"])


def _typing(page: FakePage, ctype: CommandType, args: dict[str, Any]) -> None:
    if ctype is CommandType.TEXT:
        page.nodes[0]["value"] = args["text"]
    if ctype is CommandType.CLICK and args["y"] > 200:
        page.text = "Thanks, order placed"


async def test_chain_runs_all_steps_and_checks_them() -> None:
    page = FakePage(
        [node("textbox", "Name", 10, 10, 200, 30), node("button", "Place order", 10, 300)],
        on_act=_typing,
    )
    steps = [
        Step("type", "Name", text="Ada"),
        Step("click", "Place order", expect=Expect(text_visible="order placed")),
    ]
    report = await ChainRunner(timings=QUICK).run(steps, page)
    assert report.ok and report.done == 2
    assert [o.grounded_by for o in report.outcomes] == ["dom", "dom"]
    assert page.acts[0] == (CommandType.CLICK, {"x": 110, "y": 25, "button": "left", "count": 1})
    assert page.acts[1] == (CommandType.TEXT, {"text": "Ada"})
    assert "All 2 steps ran" in report.text()
    assert page.secure == [False]  # a DOM field not marked secure


async def test_chain_tells_the_loop_when_it_types_into_a_secure_field() -> None:
    page = FakePage([node("textbox", "Password", 10, 10, 200, 30, states=("secure",))])
    report = await ChainRunner(timings=QUICK).run([Step("type", "Password", text="pw")], page)
    assert report.done == 1 and page.secure == [True]


async def test_chain_stops_when_an_expectation_fails() -> None:
    page = FakePage(
        [node("button", "Next", 10, 10), node("button", "Back", 10, 60)], text="Step 1 of 3"
    )
    steps = [
        Step("click", "Next", expect=Expect(text_visible="Step 2")),
        Step("click", "Back"),
    ]
    report = await ChainRunner(timings=QUICK).run(steps, page)
    assert not report.ok and report.reason == "expect_failed"
    assert report.done == 0 and len(page.acts) == 1
    text = report.text()
    assert "Stopped at step 1 (expect_failed). Steps 2-2 were not run." in text
    assert "Step 1 of 3" in text


async def test_chain_stops_on_ambiguous_label() -> None:
    page = FakePage([node("button", "Add", 500, 100), node("button", "Add", 500, 300)])
    report = await ChainRunner(timings=QUICK).run([Step("click", "Add")], page)
    assert report.reason == "ambiguous" and not page.acts
    assert "near" in report.evidence


async def test_chain_not_found_without_locator() -> None:
    page = FakePage([node("button", "Save", 0, 0)])
    report = await ChainRunner(timings=QUICK).run([Step("click", "Gear")], page)
    assert report.reason == "not_found" and not page.acts


async def test_chain_reports_failed_actions() -> None:
    page = FakePage([node("button", "Save", 0, 0)], fail={CommandType.CLICK})
    report = await ChainRunner(timings=QUICK).run([Step("click", "Save")], page)
    assert report.reason == "action_failed"


async def test_chain_scrolls_offscreen_targets_into_view() -> None:
    target = node("button", "Submit", 10, 1500, states=("offscreen",))

    def scrolled(page: FakePage, ctype: CommandType, args: dict[str, Any]) -> None:
        if ctype is CommandType.SCROLL:
            target["bounds"]["y"] = 400
            target["states"] = []

    page = FakePage([target], on_act=scrolled)
    report = await ChainRunner(timings=QUICK).run([Step("click", "Submit")], page)
    assert report.ok
    assert page.acts[0][0] is CommandType.SCROLL and page.acts[0][1]["dy"] == 1515 - 400
    assert page.acts[1] == (CommandType.CLICK, {"x": 60, "y": 415, "button": "left", "count": 1})


async def test_chain_checks_url_and_checked_state() -> None:
    box = node("checkbox", "Accept terms", 10, 10)

    def toggle(page: FakePage, ctype: CommandType, args: dict[str, Any]) -> None:
        box["states"] = ["checked"]
        page.url = "http://app.test/done"

    page = FakePage([box], on_act=toggle)
    steps = [
        Step("click", "Accept terms", expect=Expect(checked=True)),
        Step("press", text="Enter", expect=Expect(url_contains="/DONE")),
    ]
    report = await ChainRunner(timings=QUICK).run(steps, page)
    assert report.ok, report.text()
    assert page.acts[-1] == (CommandType.PRESS, {"keys": ["Enter"]})


class FixedLocator:
    def __init__(self, point: tuple[int, int] | None) -> None:
        self.point, self.calls = point, 0

    async def locate(self, frame: FrameBody, step: Step) -> tuple[int, int] | None:
        self.calls += 1
        return self.point


async def test_model_fallback_is_guarded_by_the_hit_target() -> None:
    # The DOM search by label finds nothing (an icon); the model points at it.
    icon = node(
        "button", "", 600, 20, 30, 30, children=(node("img", "Settings gear", 600, 20, 30, 30),)
    )
    page = FakePage([icon])
    ok = await ChainRunner(FixedLocator((615, 35)), QUICK).run(
        [Step("click", "Settings gear x")], page
    )
    assert ok.reason == "hit_mismatch"  # the label is not under the point
    good = await ChainRunner(FixedLocator((615, 35)), QUICK).run([Step("click", "gear")], page)
    # "gear" matches by DOM directly, so the model is not needed
    assert good.ok and good.outcomes[0].grounded_by == "dom"


async def test_model_fallback_clicks_when_the_label_is_under_the_point() -> None:
    page = FakePage([node("generic", "Profile menu", 600, 20, 40, 40)])

    async def no_dom(args: InspectArgs, frame: FrameBody | None = None) -> ReadbackBody:
        if args.region is None and args.kind is InspectKind.DOM:
            return ReadbackBody(id="r", kind=args.kind, payload={"nodes": []}, truncated=False)
        return await FakePage.inspect(page, args, frame)

    page.inspect = no_dom  # type: ignore[method-assign]
    locator = FixedLocator((620, 40))
    report = await ChainRunner(locator, QUICK).run([Step("click", "Profile menu")], page)
    assert report.ok and report.outcomes[0].grounded_by == "model" and locator.calls == 1
    assert page.acts == [(CommandType.CLICK, {"x": 620, "y": 40, "button": "left", "count": 1})]
    missing = await ChainRunner(FixedLocator(None), QUICK).run(
        [Step("click", "Profile menu")], page
    )
    assert missing.reason == "not_found"


async def test_chain_log_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "chain.jsonl"
    monkeypatch.setenv("ANYDIVE_CHAIN_LOG", str(path))
    page = FakePage([node("button", "Go", 0, 0)])
    await ChainRunner(timings=QUICK).run([Step("click", "Go"), Step("click", "Nope")], page, "r1")
    row = json.loads(path.read_text().splitlines()[0])
    assert row["run_id"] == "r1" and row["steps"] == 2 and row["done"] == 1
    assert row["reason"] == "not_found" and row["grounded"] == ["dom", ""]


# --- the model locator ------------------------------------------------------------------------


async def test_model_locator_converts_norm1000_and_logs_the_call() -> None:
    provider = ScriptedProvider(
        [
            *call("c1", "left_click", {"coordinate": [500, 250]}),
            ModelEvent(ModelEventKind.DONE, input_tokens=900, output_tokens=12),
        ],
        [ModelEvent(ModelEventKind.TEXT, text="NONE"), ModelEvent(ModelEventKind.DONE)],
    )
    loc = ModelLocator(provider, "qwen/qwen4-35b-a3b", coords="norm1000")
    point = await loc.locate(frame(), Step("click", "Gear", near="Profile"))
    assert point == (640, 200)
    request = provider.requests[0]
    assert request.role == "actor" and [t["name"] for t in request.tools] == ["left_click"]
    assert "'Gear'" in request.messages[0]["content"][0]["text"]
    assert await loc.locate(frame(), Step("click", "Gear")) is None
    calls = loc.drain_model_calls()
    assert len(calls) == 2 and calls[0].input_tokens == 900


def test_parse_steps_refuses_a_press_that_is_no_key() -> None:
    bad = parse_steps({"steps": [{"action": "press", "text": "<|tool_call|>Enter"}]})
    assert isinstance(bad, str) and "is not a key name" in bad
    good = parse_steps({"steps": [{"action": "press", "text": "ctrl+s"}]})
    assert not isinstance(good, str)


# --- macOS: accessibility readback, AX roles, typing into the focus ---------------------------


class KindPage(FakePage):
    """A FakePage that answers only the readback kinds a target offers (macOS: no DOM)."""

    def __init__(self, nodes: list[dict[str, Any]], kinds: set[InspectKind], **kw: Any) -> None:
        super().__init__(nodes, **kw)
        self.kinds = kinds
        self.asked: list[InspectKind] = []

    async def inspect(self, args: InspectArgs, frame: FrameBody | None = None) -> ReadbackBody:
        self.asked.append(args.kind)
        if args.kind not in self.kinds:
            raise RuntimeError(f"inspect rejected: unsupported {args.kind.value}")
        return await super().inspect(args, frame)


MAC = {InspectKind.ACCESSIBILITY, InspectKind.TEXT, InspectKind.STILL}


async def test_on_macos_the_runner_grounds_with_the_accessibility_tree() -> None:
    page = KindPage([node("AXButton", "Save", 10, 10)], MAC)
    runner = ChainRunner(timings=QUICK, tree_kind=InspectKind.ACCESSIBILITY)
    report = await runner.run([Step("click", "Save", role="button")], page)
    assert report.ok, report.text()
    assert InspectKind.DOM not in page.asked
    assert page.acts[0][0] is CommandType.CLICK


def test_pick_understands_mac_roles() -> None:
    nodes = [node("AXStaticText", "Name:", 10, 10), node("AXTextField", "Name:", 120, 10)]
    found = pick(nodes, Step("type", "Name", text="plan"))
    assert found.candidate is not None and found.candidate.x == 120
    nodes = [node("AXStaticText", "Bold", 10, 50), node("AXMenuItem", "Bold", 10, 90)]
    found = pick(nodes, Step("click", "Bold"))
    assert found.candidate is not None and found.candidate.y == 90


async def test_type_without_a_target_types_into_the_focused_element() -> None:
    steps = parse_steps({"steps": [{"action": "type", "text": "Weekly plan"}]})
    assert isinstance(steps, list) and steps[0].target == ""
    assert "focused" in steps[0].describe()
    page = KindPage([], MAC)
    report = await ChainRunner(timings=QUICK, tree_kind=InspectKind.ACCESSIBILITY).run(steps, page)
    assert report.ok, report.text()
    assert page.acts == [(CommandType.TEXT, {"text": "Weekly plan"})]
    assert page.secure == [None]  # nothing says whether the focus is secure


def test_a_click_still_needs_a_target() -> None:
    assert isinstance(parse_steps({"steps": [{"action": "click"}]}), str)
