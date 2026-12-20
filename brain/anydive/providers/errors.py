"""Typed provider errors (A-6.1). Messages never contain keys or request headers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

__all__ = [
    "AuthError",
    "BadRequest",
    "NetworkError",
    "ProviderError",
    "RateLimited",
    "ServerError",
    "StreamError",
    "error_for_status",
    "error_text",
    "retry_after",
]


class ProviderError(Exception):
    """A model call failed. ``retryable`` says whether the same request may succeed later."""

    retryable = False

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    def describe(self) -> str:
        """``Name(status): message``, safe to log."""
        status = f"({self.status})" if self.status else ""
        return f"{type(self).__name__}{status}: {self}"


class AuthError(ProviderError):
    """The key is missing, wrong or lacks credit (401, 402, 403)."""


class BadRequest(ProviderError):
    """The provider rejected the request (400, 404, 413, 422). Retrying will not help."""


class RateLimited(ProviderError):
    """Too many requests (429). ``retry_after_s`` is the server's hint, if any."""

    retryable = True

    def __init__(
        self, message: str, status: int | None = 429, retry_after_s: float | None = None
    ) -> None:
        super().__init__(message, status)
        self.retry_after_s = retry_after_s


class ServerError(ProviderError):
    """The provider or an upstream failed (408, 5xx)."""

    retryable = True


class NetworkError(ProviderError):
    """No response: connection, TLS or timeout before the first byte."""

    retryable = True


class StreamError(ProviderError):
    """The stream broke or carried an error after it started. Not retried: events were sent."""


def error_for_status(
    status: int, message: str, retry_after_s: float | None = None
) -> ProviderError:
    """The typed error for an HTTP status."""
    if status in (401, 402, 403):
        return AuthError(message, status)
    if status == 429:
        return RateLimited(message, status, retry_after_s)
    if status == 408 or status >= 500:
        return ServerError(message, status)
    return BadRequest(message, status)


def retry_after(headers: Mapping[str, str]) -> float | None:
    """Seconds from a ``Retry-After`` header, when it is a number."""
    raw = headers.get("retry-after")
    try:
        return float(raw) if raw is not None else None
    except ValueError:
        return None


def error_text(raw: str) -> str:
    """The message of an error body, cut short. Bodies never carry request headers."""
    try:
        data: Any = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:200] or "no body"
    err = data.get("error") if isinstance(data, Mapping) else None
    if isinstance(err, Mapping):
        return str(err.get("message", "error"))[:300]
    return str(data)[:200]
