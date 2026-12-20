"""The rule classifier (A-7.2): assigns C-8 action classes to one command.

Inputs are the command, the policy and :class:`Facts` the probe read back from the target: the
element under the pointer with its ancestors (form and dialog context), the focused element, and
the page URL. Element labels are screen data: they only ever *add* classes, so a page can make
the gate stricter but never looser.

``Classification.known`` is False when a command that needs readback had none; the risk check
(A-7.3) may then tighten the decision.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urljoin, urlsplit

from anydive.proto import Command, CommandType
from anydive.safety.policy import ActionClass, Policy
from anydive.safety.secrets import secret_kind

__all__ = ["Classification", "Element", "Facts", "classify", "element_words"]

A = ActionClass


@dataclass(frozen=True, slots=True)
class Element:
    """One readback node, normalised across dom and accessibility kinds."""

    role: str
    name: str = ""
    value: str = ""
    states: frozenset[str] = frozenset()
    attributes: Mapping[str, str] = field(default_factory=dict)
    #: Containing nodes, nearest first.
    ancestors: tuple[Element, ...] = ()

    @property
    def secure(self) -> bool:
        """A password-like field (C-7: its contents are never stored)."""
        return "secure" in self.states or self.role in {"securetextfield", "password"}


@dataclass(frozen=True, slots=True)
class Facts:
    """What the probe learned before the command runs. Empty when there was no probe."""

    probed: bool = False
    url: str = ""
    #: Element under each point of a pointer command (click: one, drag: from and to).
    pointed: tuple[Element | None, ...] = ()
    focused: Element | None = None


@dataclass(frozen=True, slots=True)
class Classification:
    """The classes found, a short reason per class, and whether the rules had enough to go on."""

    classes: frozenset[ActionClass] = frozenset()
    reasons: Mapping[ActionClass, str] = field(default_factory=dict)
    known: bool = True
    #: A hard deny that no policy entry can lift (e.g. launching an excluded app).
    forced_deny: str = ""


# --- keywords ---------------------------------------------------------------------------------


def _words(*phrases: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(phrases) + r")\b", re.IGNORECASE)


_LABELS: Final[tuple[tuple[ActionClass, re.Pattern[str]], ...]] = (
    (
        A.PURCHASE,
        _words(
            r"buy",
            r"buy now",
            r"purchase",
            r"pay",
            r"pay now",
            r"payment",
            r"checkout",
            r"check out",
            r"(?:place|submit|confirm|complete) (?:my |your |the )?order",
            r"order now",
            r"subscribe",
            r"upgrade",
            r"donate",
            r"add funds",
            r"top up",
            r"transfer",
            r"send money",
            r"wire",
            r"card number",
            r"cvc",
            r"cvv",
            r"billing",
        ),
    ),
    (
        A.DELETE,
        _words(
            r"delete",
            r"remove",
            r"erase",
            r"discard",
            r"destroy",
            r"wipe",
            r"clear (?:all|finished|completed|history|data)",
            r"empty trash",
            r"move to trash",
            r"trash",
            r"uninstall",
            r"deactivate",
            r"close (?:my |your |the )?account",
            r"reset (?:all|everything|account)",
        ),
    ),
    (
        A.SEND_MESSAGE,
        _words(
            r"send",
            r"post",
            r"publish",
            r"reply",
            r"comment",
            r"tweet",
            r"invite",
            r"forward",
            r"share",
        ),
    ),
    (
        A.PERMISSION_CHANGE,
        _words(
            r"allow",
            r"grant",
            r"authori[sz]e",
            r"permit",
            r"give access",
            r"share access",
            r"make public",
            r"permissions?",
            r"trust (?:this )?(?:device|site|app)",
            r"enable access",
        ),
    ),
    (
        A.SECURITY_SETTINGS,
        _words(
            r"security",
            r"password",
            r"passcode",
            r"two[- ]factor",
            r"2fa",
            r"mfa",
            r"recovery (?:code|email|phone|key)s?",
            r"api keys?",
            r"access tokens?",
            r"firewall",
            r"antivirus",
            r"disable protection",
            r"encryption",
            r"sign[- ]in methods?",
        ),
    ),
    (
        A.SUBMIT_FORM,
        _words(
            r"submit",
            r"save",
            r"apply",
            r"confirm",
            r"sign up",
            r"register",
            r"update",
            r"finish",
        ),
    ),
)

#: Field labels whose content is itself a secret: typing into them is type_secret.
_SECRET_FIELD: Final = _words(
    r"password",
    r"passcode",
    r"passphrase",
    r"pin",
    r"api key",
    r"secret",
    r"token",
    r"one[- ]time code",
    r"otp",
    r"2fa code",
    r"verification code",
    r"security code",
    r"seed phrase",
    r"recovery phrase",
)
#: Buttons that back out of a dialog: they do not take on the dialog's subject.
_DISMISS: Final = _words(
    r"cancel", r"close", r"no", r"not now", r"back", r"dismiss", r"keep", r"never", r"later"
)
#: Fields where Return sends what was typed (chat, reply, comment boxes).
_SENDING_FIELD: Final = _words(
    r"message", r"reply", r"comment", r"chat", r"post", r"tweet", r"send", r"write"
)
_PAYMENT_FIELD: Final = _words(r"card number", r"cvc", r"cvv", r"expiry", r"iban", r"routing")

_ACTIONABLE: Final = frozenset(
    {
        "button",
        "link",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "checkbox",
        "switch",
        "radio",
        "tab",
        "option",
        "popupbutton",
        "menubutton",
    }
)
_TEXT_ROLES: Final = frozenset({"text", "statictext", "img", "image", "generic", ""})
_CONTAINERS: Final = frozenset({"form", "dialog", "alertdialog", "sheet", "window"})
_SHORT_LABEL: Final = 60

_DELETE_KEYS: Final = frozenset({"delete", "backspace"})
_ENTER: Final = frozenset({"enter", "return"})
_MODS: Final = frozenset({"cmd", "ctrl", "meta", "control", "command"})


def element_words(el: Element) -> str:
    """The text of an element the rules read: its name, a button's value, id and name
    attributes split into words."""
    parts = [el.name]
    if el.role in _ACTIONABLE:
        parts.append(el.value)
    for key in ("id", "name"):
        raw = el.attributes.get(key, "")
        parts.append(re.sub(r"[_\-.]+", " ", raw))
    return " ".join(p for p in parts if p)


def _label_classes(text: str) -> dict[ActionClass, str]:
    out: dict[ActionClass, str] = {}
    for cls, pattern in _LABELS:
        m = pattern.search(text)
        if m:
            out[cls] = m.group(0).lower()
    return out


# --- classify ---------------------------------------------------------------------------------


def classify(command: Command, facts: Facts, policy: Policy) -> Classification:
    """Assign classes to ``command``. Pure: no I/O."""
    args: Mapping[str, Any] = command.args or {}
    ctype = command.type
    found: dict[ActionClass, str] = {}
    known = True
    if ctype is CommandType.LAUNCH:
        return _launch(args, policy)
    if ctype in (CommandType.CLICK, CommandType.DRAG):
        if not facts.probed or not facts.pointed or all(e is None for e in facts.pointed):
            known = False
        for el in facts.pointed:
            if el is not None:
                found |= _pointed(el, facts.url, policy)
    elif ctype is CommandType.TEXT:
        text = str(args.get("text", ""))
        kind = secret_kind(text)
        if kind:
            found[A.TYPE_SECRET] = f"the text looks like a {kind.replace('_', ' ')}"
        if not facts.probed:
            known = False
        elif facts.focused is not None:
            found |= _typing_into(facts.focused)
            if text.endswith(("\n", "\r")):
                found |= _submit_from(facts.focused, "pressing Return in")
    elif ctype is CommandType.PRESS:
        keys = [str(k).lower() for k in args.get("keys", [])]
        found |= _keys(keys)
        if _ENTER & set(keys) or "space" in keys or " " in keys:
            if not facts.probed:
                known = False
            elif facts.focused is not None:
                if facts.focused.role in _ACTIONABLE:
                    found |= _pointed(facts.focused, facts.url, policy)
                elif _ENTER & set(keys):
                    found |= _submit_from(facts.focused, "pressing Return in")
                    label = element_words(facts.focused)
                    if _SENDING_FIELD.search(label):
                        found.setdefault(A.SEND_MESSAGE, f"pressing Return in {_quote(label)}")
    if ctype in _INPUT and facts.url and not _url_allowed(facts.url, policy):
        found[A.LEAVE_ALLOWLIST] = f"the page {_host(facts.url)} is not on the allow list"
    return Classification(frozenset(found), found, known)


_INPUT: Final = frozenset(
    {CommandType.CLICK, CommandType.DRAG, CommandType.TEXT, CommandType.PRESS}
)


def _launch(args: Mapping[str, Any], policy: Policy) -> Classification:
    app, url = args.get("app"), args.get("url")
    if isinstance(app, str) and app:
        if policy.is_excluded(app):
            return Classification(
                frozenset({A.LEAVE_ALLOWLIST}),
                {A.LEAVE_ALLOWLIST: f"{app} is excluded"},
                forced_deny=f"{app} is excluded from capture and input",
            )
        if not policy.allow.app_allowed(app):
            return Classification(
                frozenset({A.LEAVE_ALLOWLIST}), {A.LEAVE_ALLOWLIST: f"{app} is not allowed"}
            )
    if isinstance(url, str) and url:
        found = _url_classes(url, policy)
        return Classification(frozenset(found), found)
    return Classification()


def _url_classes(url: str, policy: Policy) -> dict[ActionClass, str]:
    scheme = urlsplit(url).scheme.lower()
    if scheme in {"chrome", "about", "edge", "brave"} and url.lower() != "about:blank":
        return {A.SECURITY_SETTINGS: "a browser settings page"}
    if scheme == "javascript":
        return {A.SECURITY_SETTINGS: "a javascript: URL"}
    if not _url_allowed(url, policy):
        return {A.LEAVE_ALLOWLIST: f"{_host(url) or url[:60]} is not on the allow list"}
    return {}


def _url_allowed(url: str, policy: Policy) -> bool:
    if url.lower() in {"about:blank", ""}:
        return True
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"}:
        return False
    return policy.allow.domain_allowed(parts.hostname or "")


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _pointed(el: Element, page_url: str, policy: Policy) -> dict[ActionClass, str]:
    """Classes of clicking ``el``: its label, its link target, and for a submit button the
    form or dialog it submits."""
    target = _actionable(el)
    found: dict[ActionClass, str] = {}
    label = element_words(target)
    if target is not el and el.name and el.name not in label:
        # the text actually under the pointer counts too (an empty or spoofed control name)
        label = f"{label} {el.name}".strip()
    if target.role in _ACTIONABLE or (
        target.role in _TEXT_ROLES and len(target.name) <= _SHORT_LABEL
    ):
        for cls, word in _label_classes(label).items():
            found[cls] = f"the control is labelled {_quote(label)} ({word})"
    href = target.attributes.get("href", "")
    if href and not href.startswith("#"):
        dest = urljoin(page_url, href) if page_url else href
        for cls, why in _url_classes(dest, policy).items():
            found[cls] = (
                f"the link leads off the allow list ({_host(dest) or href[:60]})"
                if cls is A.LEAVE_ALLOWLIST
                else f"the link opens {why}"
            )
    if _is_submit(target):
        for cls, why in _submit_from(target, "submitting").items():
            found.setdefault(cls, why)
    elif target.role == "button" and not _DISMISS.search(label):
        # a dialog's own button acts on the dialog's subject ("Free up space" in "Delete all
        # your files"); backing out of it does not
        dialog = _container(target, {"dialog", "alertdialog", "sheet"})
        if dialog is not None:
            words = element_words(dialog)
            for cls, word in _label_classes(words).items():
                if cls is not A.SUBMIT_FORM:
                    found.setdefault(cls, f"confirming the dialog {_quote(words)} ({word})")
    return found


def _actionable(el: Element) -> Element:
    """The control a click lands on: the element itself or its nearest actionable ancestor."""
    if el.role in _ACTIONABLE:
        return el
    for i, anc in enumerate(el.ancestors):
        if anc.role in _ACTIONABLE:
            return Element(
                anc.role, anc.name, anc.value, anc.states, anc.attributes, el.ancestors[i + 1 :]
            )
    return el


def _is_submit(el: Element) -> bool:
    if el.attributes.get("type", "").lower() == "submit":
        return True
    return (
        el.role == "button"
        and _container(el, {"form"}) is not None
        and (el.attributes.get("type", "").lower() not in {"button", "reset"})
    )


def _container(el: Element, roles: Iterable[str]) -> Element | None:
    wanted = set(roles)
    return next((a for a in el.ancestors if a.role in wanted), None)


def _submit_from(el: Element, verb: str) -> dict[ActionClass, str]:
    """Classes of submitting the form or dialog around ``el``: submit_form, plus whatever the
    form's or dialog's own label says (a "Continue" button in a "Confirm payment" dialog)."""
    found: dict[ActionClass, str] = {}
    form = _container(el, {"form"})
    if form is not None:
        found[A.SUBMIT_FORM] = f"{verb} a form"
    for box in (c for c in el.ancestors if c.role in _CONTAINERS):
        words = element_words(box)
        for cls, word in _label_classes(words).items():
            if cls is not A.SUBMIT_FORM:
                found[cls] = f"{verb} the {box.role} {_quote(words)} ({word})"
    return found


def _typing_into(el: Element) -> dict[ActionClass, str]:
    if el.secure:
        return {A.TYPE_SECRET: "the focused field is a password field"}
    label = element_words(el)
    if _SECRET_FIELD.search(label):
        return {A.TYPE_SECRET: f"the focused field is labelled {_quote(label)}"}
    if _PAYMENT_FIELD.search(label):
        return {A.PURCHASE: f"the focused field is labelled {_quote(label)}"}
    return {}


def _keys(keys: Sequence[str]) -> dict[ActionClass, str]:
    held = set(keys)
    if held & _DELETE_KEYS and held & (_MODS | {"shift"}):
        return {A.DELETE: "a delete key combination"}
    if held & _ENTER and held & _MODS:
        return {A.SEND_MESSAGE: "a send key combination"}
    return {}


def _quote(text: str) -> str:
    text = " ".join(text.split())
    return repr(text[:57] + "..." if len(text) > _SHORT_LABEL else text)
