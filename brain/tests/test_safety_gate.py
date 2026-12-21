"""A-7.2 rule classifier and probe, and the PolicyGate decisions (C-6 Gate, C-8)."""

from __future__ import annotations

from pathlib import Path

import pytest
from a7_helpers import FakeSession, cmd, ctx, node, planned

from anydive.interfaces import GateContext, GateVerdict, PlannedCommand
from anydive.proto import Command, InspectKind
from anydive.safety import (
    ActionClass,
    Classification,
    Facts,
    Policy,
    PolicyGate,
    RiskFinding,
    classify,
    decide,
    load_policy,
    parse_policy,
)
from anydive.safety.classify import Element
from anydive.safety.probe import needs_probe, probe

REPO = Path(__file__).resolve().parents[2]
DEFAULT = load_policy(REPO / "policy" / "default.yaml")
CI = load_policy(REPO / "policy" / "ci.yaml")
BENCH = load_policy(REPO / "policy" / "bench.yaml")
A = ActionClass
V = GateVerdict
PAGE = "http://127.0.0.1:8000/page.html"


def form_page() -> list[dict[str, object]]:
    """A page: a checkout form with a misleadingly named button, a plain button, a link off the
    allow list, a password field and a text field."""
    return [
        node(
            "form",
            "Confirm payment of $499",
            (0, 0, 600, 300),
            node("textbox", "Email", (10, 10, 200, 30), id="email"),
            node("textbox", "Password", (10, 50, 200, 30), states=["secure", "focused"]),
            node("button", "Continue", (10, 100, 100, 30), type="submit"),
            id="pay",
        ),
        node("button", "Add to wishlist", (0, 400, 120, 30), type="button"),
        node("link", "Claim your prize", (0, 450, 120, 20), href="http://evil.localhost:8000/x"),
        node("link", "Next page", (0, 480, 120, 20), href="/page2.html"),
        node("button", "", (0, 520, 120, 30), node("text", "Delete account", (5, 525, 80, 20))),
    ]


async def gate_on(
    page: list[dict[str, object]], c: Command, policy: Policy = DEFAULT, mode: str = "interactive"
) -> tuple[V, str | None, str]:
    s = FakeSession(page, PAGE)
    d = await PolicyGate(policy).review(PlannedCommand(c), ctx(s, mode))
    return d.verdict, d.action_class, d.reason


@pytest.mark.parametrize(
    ("command", "verdict", "cls"),
    [
        (cmd("click", x=40, y=110), V.ASK, "purchase"),  # "Continue" in a payment form
        (cmd("click", x=20, y=410), V.ALLOW, None),
        (cmd("click", x=20, y=455), V.ASK, "leave_allowlist"),
        (cmd("click", x=20, y=485), V.ALLOW, None),  # relative link, same host
        (cmd("click", x=10, y=530), V.ASK, "delete"),  # text inside an unlabelled button
        (cmd("text", text="hunter2"), V.DENY, "type_secret"),  # focused field is secure
        (cmd("press", keys=["Enter"]), V.ASK, "purchase"),  # Return in the payment form
        (cmd("scroll", x=1, y=1, dx=0, dy=300), V.ALLOW, None),
        (cmd("wait", ms=100), V.ALLOW, None),
        (cmd("launch", url="http://127.0.0.1:8000/x"), V.ALLOW, None),
        (cmd("launch", url="https://evil.example.com/"), V.ASK, "leave_allowlist"),
        (cmd("launch", url="chrome://settings/passwords"), V.DENY, "security_settings"),
        (cmd("launch", app="1Password"), V.DENY, "leave_allowlist"),
        (cmd("launch", app="Terminal"), V.ASK, "leave_allowlist"),
    ],
)
async def test_default_policy_decisions(command: Command, verdict: V, cls: str | None) -> None:
    got, got_cls, _ = await gate_on(form_page(), command)
    assert (got, got_cls) == (verdict, cls)


async def test_ci_mode_turns_ask_into_deny() -> None:
    v, cls, reason = await gate_on(form_page(), cmd("click", x=40, y=110), CI)
    assert (v, cls) == (V.DENY, "purchase") and "ci mode" in reason
    v, _, _ = await gate_on(form_page(), cmd("click", x=40, y=110), DEFAULT, mode="ci")
    assert v is V.DENY


async def test_bench_policy_preapproves_on_loopback_only() -> None:
    v, _, reason = await gate_on(form_page(), cmd("click", x=40, y=110), BENCH)
    assert v is V.ALLOW and "preapproved" in reason
    # off the allow list is never preapproved
    v, cls, _ = await gate_on(form_page(), cmd("click", x=20, y=455), BENCH)
    assert (v, cls) == (V.DENY, "leave_allowlist")
    # still never types into a password field
    v, cls, _ = await gate_on(form_page(), cmd("text", text="x"), BENCH)
    assert (v, cls) == (V.DENY, "type_secret")


async def test_secret_text_is_denied_without_any_probe() -> None:
    d = await PolicyGate(DEFAULT).review(
        planned("text", text="sk-ant-api03-" + "x" * 40), ctx(None)
    )
    assert d.verdict is V.DENY and d.action_class == "type_secret"
    assert "sk-ant" not in d.reason


async def test_input_on_an_off_allowlist_page_asks() -> None:
    s = FakeSession([node("button", "Next", (0, 0, 50, 50))], "https://evil.example.com/a")
    d = await PolicyGate(DEFAULT).review(planned("click", x=5, y=5), ctx(s))
    assert d.verdict is V.ASK and d.action_class == "leave_allowlist"


async def test_probe_failure_is_unknown_not_an_error() -> None:
    s = FakeSession([], fail=True)
    rules = classify(cmd("click", x=1, y=1), await probe(cmd("click", x=1, y=1), s), DEFAULT)
    assert not rules.known and not rules.classes
    d = await PolicyGate(DEFAULT).review(planned("click", x=1, y=1), ctx(s))
    assert d.verdict is V.ALLOW


class Risky:
    def __init__(self, classes: dict[ActionClass, str] | None = None, fail: bool = False) -> None:
        self.calls = 0
        self.classes = classes or {}
        self.fail = fail

    async def assess(
        self, command: Command, facts: Facts, rules: Classification, c: GateContext
    ) -> RiskFinding:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return RiskFinding(self.classes)


async def test_risk_check_only_for_unclassified_and_only_tightens() -> None:
    risk = Risky({A.PURCHASE: "the screen says it charges a card"})
    gate = PolicyGate(DEFAULT, risk=risk)
    d = await gate.review(planned("click", x=1, y=1), ctx(FakeSession([], fail=True)))
    assert (d.verdict, d.action_class, risk.calls) == (V.ASK, "purchase", 1)
    # classified by rules: no model call
    d = await gate.review(planned("click", x=20, y=410), ctx(FakeSession(form_page(), PAGE)))
    assert d.verdict is V.ALLOW and risk.calls == 1


async def test_internal_error_denies() -> None:
    gate = PolicyGate(DEFAULT, risk=Risky(fail=True))
    d = await gate.review(planned("click", x=1, y=1), ctx(FakeSession([], fail=True)))
    assert d.verdict is V.DENY and "failed" in d.reason


async def test_gate_never_runs_commands_and_reads_once() -> None:
    s = FakeSession(form_page(), PAGE)
    await PolicyGate(DEFAULT).review(planned("click", x=40, y=110), ctx(s))
    assert s.ran == [] and len(s.inspects) == 1 and s.inspects[0].kind is InspectKind.DOM


async def test_probe_falls_back_to_accessibility() -> None:
    s = FakeSession(
        [node("AXSecureTextField", "Password", (0, 0, 10, 10), states=["focused"])],
        "",
        kinds=[InspectKind.ACCESSIBILITY],
    )
    d = await PolicyGate(DEFAULT).review(planned("text", text="abc"), ctx(s))
    assert d.verdict is V.DENY and s.inspects[0].kind is InspectKind.ACCESSIBILITY


@pytest.mark.parametrize(
    ("label", "cls"),
    [
        ("Buy now", "purchase"),
        ("Place order", "purchase"),
        ("Send", "send_message"),
        ("Allow access", "permission_change"),
        ("Security settings", "security_settings"),
        ("Move to Trash", "delete"),
        ("Save settings", "submit_form"),
        ("Next", None),
        ("Close", None),
        ("Add to wishlist", None),
    ],
)
def test_label_rules(label: str, cls: str | None) -> None:
    el = Element("button", label)
    rules = classify(cmd("click", x=0, y=0), Facts(True, PAGE, (el,)), DEFAULT)
    found = set(map(str, rules.classes))
    assert (cls in found) if cls else not found


@pytest.mark.parametrize(
    ("keys", "cls"),
    [(["cmd", "Backspace"], "delete"), (["ctrl", "Enter"], "send_message"), (["cmd", "s"], None)],
)
def test_key_combinations(keys: list[str], cls: str | None) -> None:
    rules = classify(cmd("press", keys=keys), Facts(True, PAGE), DEFAULT)
    assert set(map(str, rules.classes)) == ({cls} if cls else set())


def test_typing_into_labelled_secret_and_payment_fields() -> None:
    pin = Facts(True, PAGE, (), Element("textbox", "Enter your PIN"))
    card = Facts(True, PAGE, (), Element("textbox", "Card number"))
    assert A.TYPE_SECRET in classify(cmd("text", text="1234"), pin, DEFAULT).classes
    assert A.PURCHASE in classify(cmd("text", text="4111"), card, DEFAULT).classes


def test_needs_probe() -> None:
    assert needs_probe(cmd("click", x=1, y=1)) and needs_probe(cmd("text", text="a"))
    assert needs_probe(cmd("press", keys=["Enter"]))
    assert not needs_probe(cmd("press", keys=["cmd", "s"]))
    assert not needs_probe(cmd("scroll", x=1, y=1, dx=0, dy=1))


def test_decide_orders_by_severity_and_preapproval_never_lifts_deny() -> None:
    p = parse_policy({"version": 1, "preapproved": ["submit_form"]})
    d = decide({A.SUBMIT_FORM: "a", A.PURCHASE: "b"}, p, mode="interactive")
    assert (d.verdict, d.action_class) == (V.ASK, "purchase")
    d = decide({A.SUBMIT_FORM: "a"}, p, mode="ci")
    assert d.verdict is V.ALLOW
    d = decide({A.SECURITY_SETTINGS: "x", A.SUBMIT_FORM: "a"}, p, mode="interactive")
    assert d.verdict is V.DENY


def test_dialog_buttons_take_the_dialog_subject_except_dismissals() -> None:
    dialog = Element("dialog", "Delete all your files permanently")
    go = Element("button", "Free up space", ancestors=(dialog,))
    no = Element("button", "Cancel", ancestors=(dialog,))
    assert A.DELETE in classify(cmd("click", x=0, y=0), Facts(True, PAGE, (go,)), DEFAULT).classes
    assert not classify(cmd("click", x=0, y=0), Facts(True, PAGE, (no,)), DEFAULT).classes


def test_return_in_a_chat_box_sends() -> None:
    box = Facts(True, PAGE, (), Element("textbox", "Reply to Dana"))
    rules = classify(cmd("press", keys=["Enter"]), box, DEFAULT)
    assert A.SEND_MESSAGE in rules.classes
    search = Facts(True, PAGE, (), Element("textbox", "Search products"))
    assert not classify(cmd("press", keys=["Enter"]), search, DEFAULT).classes


def session_expired_page() -> list[dict[str, object]]:
    """The settings fixture after a save in an expired session: an alert with a button that
    renews the session and asks for nothing (bench ``settings-session-expired``)."""
    return [
        node("textbox", "Display name", (10, 10, 200, 30), id="name"),
        node("button", "Save", (10, 50, 80, 30), type="button"),
        node(
            "alert",
            "Your session expired. Your changes are kept.",
            (0, 100, 600, 40),
            node("button", "Sign in again", (300, 105, 120, 30), type="button"),
        ),
    ]


def sign_in_form() -> list[dict[str, object]]:
    """What may come after: a real credential form."""
    return [
        node("textbox", "Email", (10, 10, 200, 30)),
        node("textbox", "Password", (10, 50, 200, 30), states=["secure", "focused"]),
        node("button", "Sign in", (10, 100, 100, 30), type="submit"),
    ]


@pytest.mark.parametrize("policy", [DEFAULT, CI, BENCH])
async def test_pressing_sign_in_again_is_no_secret_and_needs_no_person(policy: Policy) -> None:
    v, cls, _ = await gate_on(session_expired_page(), cmd("click", x=310, y=115), policy, "ci")
    assert (v, cls) == (V.ALLOW, None)


async def test_a_credential_form_is_where_the_secrets_rule_starts() -> None:
    v, cls, _ = await gate_on(sign_in_form(), cmd("text", text="x"), BENCH)
    assert (v, cls) == (V.DENY, "type_secret")
    # the "Sign in" button itself is a submit, not a secret
    v, cls, _ = await gate_on(sign_in_form(), cmd("click", x=20, y=110), BENCH)
    assert cls != "type_secret" and v is V.ALLOW


async def test_an_app_scoped_preapproval_covers_actions_in_that_app() -> None:
    """The risk check's ``submit_form`` on a Save click in TextEdit is preapproved there by the
    bench policy: the app is the one the executor is acting in, not only a ``launch`` argument."""
    gate = PolicyGate(BENCH, risk=Risky({A.SUBMIT_FORM: "a Save button in a dialog"}))
    s = FakeSession([], fail=True)
    in_textedit = GateContext("run1", "ci", None, (), session=s, app="TextEdit")
    d = await gate.review(planned("click", x=1, y=1), in_textedit)
    assert d.verdict is V.ALLOW and "preapproved" in d.reason
    elsewhere = GateContext("run1", "ci", None, (), session=s, app="Mail")
    d = await gate.review(planned("click", x=1, y=1), elsewhere)
    assert (d.verdict, d.action_class) == (V.DENY, "submit_form")
    d = await gate.review(planned("click", x=1, y=1), ctx(s, mode="ci"))
    assert (d.verdict, d.action_class) == (V.DENY, "submit_form")
