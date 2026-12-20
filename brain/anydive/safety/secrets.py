"""The secrets rule (A-7.6): the agent never types a password, key or token.

:func:`secret_kind` names the kind of secret a piece of text looks like, or returns None. It
matches well-known key and token formats, private key blocks, and the exact values of secret
environment variables of this process (so a key the brain holds can never be typed out, even in
a format the patterns do not know). It never returns or logs the matched text.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Final

__all__ = ["secret_kind"]

_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}")),
    ("openrouter_key", re.compile(r"sk-or-(?:v1-)?[A-Za-z0-9]{16,}")),
    ("openai_key", re.compile(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe_key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-.=]{20,}")),
    (
        "labelled_secret",
        re.compile(
            r"(?i)\b(?:password|passwd|api[_\- ]?key|secret|access[_\- ]?token|auth[_\- ]?token)"
            r"\s*[:=]\s*\S{6,}"
        ),
    ),
)

_ENV_HINTS: Final = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD")
_MIN_ENV_SECRET: Final = 8


def secret_kind(text: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The kind of secret ``text`` contains, or None. ``environ`` defaults to ``os.environ``."""
    if not text:
        return None
    for name, pattern in _PATTERNS:
        if pattern.search(text):
            return name
    env = os.environ if environ is None else environ
    for var, value in env.items():
        if (
            len(value) >= _MIN_ENV_SECRET
            and any(h in var.upper() for h in _ENV_HINTS)
            and value in text
        ):
            return "environment_secret"
    return None
