"""Client for OpenRouter's Decisions API (A-6, "decider" provider).

A decision model answers typed questions about a *state* made of text and images, in one short
non-streaming call:

| Question type | Answer |
| --- | --- |
| ``noul`` | ``noul``: probability in [0, 1] that the statement is true |
| ``choice`` | ``choice`` and ``probabilities`` over the ``criteria`` keys |
| ``score`` | ``score`` |
| ``box`` | ``box`` {top, bottom, left, right} as fractions of the image, and ``confidence`` |

Used by the judge (``noul`` over a frame and readback) and the grounding helper (``box`` for a
named target). Model ids come from the registry (``api = "decisions"``), never from code.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import httpx2

from anydive.config import Secret
from anydive.providers.errors import (
    BadRequest,
    NetworkError,
    ProviderError,
    RateLimited,
    error_for_status,
    error_text,
    retry_after,
)
from anydive.providers.openrouter import OPENROUTER_BASE_URL, RetryPolicy

__all__ = ["Answer", "Box", "DecisionResult", "DecisionsClient", "Question"]

_TYPES: Final = frozenset({"noul", "choice", "score", "box"})


@dataclass(frozen=True, slots=True)
class Question:
    """One typed question. ``criteria`` is required for ``choice`` and useful for ``noul``."""

    type: str
    instructions: str
    criteria: Mapping[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        """The question as the API expects it."""
        if self.type not in _TYPES:
            raise ValueError(f"question type must be one of {sorted(_TYPES)}")
        body: dict[str, Any] = {"type": self.type, "instructions": self.instructions}
        if self.criteria:
            body["criteria"] = dict(self.criteria)
        return body


@dataclass(frozen=True, slots=True)
class Box:
    """A box as fractions of the image (0 = left/top edge, 1 = right/bottom edge)."""

    left: float
    top: float
    right: float
    bottom: float

    def center_px(self, width: int, height: int) -> tuple[int, int]:
        """The centre in pixels of an image of ``width`` x ``height``."""
        x = (self.left + self.right) / 2 * width
        y = (self.top + self.bottom) / 2 * height
        return round(min(max(x, 0), width - 1)), round(min(max(y, 0), height - 1))

    @property
    def valid(self) -> bool:
        """Inside the image and not empty."""
        inside = all(0.0 <= v <= 1.0 for v in (self.left, self.top, self.right, self.bottom))
        return inside and self.right > self.left and self.bottom > self.top


@dataclass(frozen=True, slots=True)
class Answer:
    """One answer. Only the fields of its question type are set."""

    type: str
    noul: float | None = None
    choice: str | None = None
    probabilities: Mapping[str, float] = field(default_factory=dict)
    score: float | None = None
    box: Box | None = None
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """All answers of one call, with its cost and wall-clock time."""

    answers: Mapping[str, Answer]
    model: str
    cost_usd: float | None
    elapsed_ms: float
    input_tokens: int = 0


def _answer(raw: Mapping[str, Any]) -> Answer:
    kind = str(raw.get("type", ""))
    box = raw.get("box")
    parsed_box = None
    if isinstance(box, Mapping):
        try:
            parsed_box = Box(
                float(box["left"]), float(box["top"]), float(box["right"]), float(box["bottom"])
            )
        except (KeyError, TypeError, ValueError):
            parsed_box = None
    probs = raw.get("probabilities")
    return Answer(
        type=kind,
        noul=_num(raw.get("noul")),
        choice=str(raw["choice"]) if raw.get("choice") is not None else None,
        probabilities={str(k): float(v) for k, v in probs.items()}
        if isinstance(probs, Mapping)
        else {},
        score=_num(raw.get("score")),
        box=parsed_box,
        confidence=_num(raw.get("confidence")),
    )


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def image_part(png_base64: str, media_type: str = "image/png") -> dict[str, Any]:
    """A state entry holding one image."""
    return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{png_base64}"}}


class DecisionsClient:
    """Calls ``POST /decisions``. ``client`` injects an ``httpx2.AsyncClient`` for tests."""

    def __init__(
        self,
        api_key: Secret | None,
        *,
        base_url: str = OPENROUTER_BASE_URL,
        client: httpx2.AsyncClient | None = None,
        retry: RetryPolicy | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("OPENROUTER_API_KEY is not set (C-9)")
        self._key = api_key
        self._url = base_url.rstrip("/") + "/decisions"
        self._client = client or httpx2.AsyncClient(timeout=timeout_s)
        self._retry = retry or RetryPolicy(attempts=2)

    async def decide(
        self,
        model: str,
        state: Sequence[str | Mapping[str, Any]],
        questions: Mapping[str, Question],
    ) -> DecisionResult:
        """Ask ``questions`` about ``state``. Raises a :class:`ProviderError` on failure."""
        body = {
            "model": model,
            "state": [s if isinstance(s, str) else dict(s) for s in state],
            "questions": {k: q.to_json() for k, q in questions.items()},
        }
        headers = {"Content-Type": "application/json", "X-Title": "AnyDive"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key.reveal()}"
        started = time.monotonic()
        attempt = 0
        while True:
            attempt += 1
            try:
                return self._parse(await self._post(body, headers), model, started, questions)
            except ProviderError as exc:
                if not exc.retryable or attempt >= self._retry.attempts:
                    raise
                hint = exc.retry_after_s if isinstance(exc, RateLimited) else None
                await asyncio.sleep(self._retry.delay(attempt, hint))

    async def _post(self, body: Mapping[str, Any], headers: Mapping[str, str]) -> Any:
        try:
            resp = await self._client.post(self._url, json=body, headers=dict(headers))
        except (httpx2.TimeoutException, httpx2.TransportError) as exc:
            raise NetworkError(type(exc).__name__) from exc
        if resp.status_code != 200:
            raise error_for_status(
                resp.status_code, error_text(resp.text), retry_after(resp.headers)
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise BadRequest("decisions answer is not JSON", resp.status_code) from exc

    def _parse(
        self, data: Any, model: str, started: float, questions: Mapping[str, Question]
    ) -> DecisionResult:
        raw = data.get("answers") if isinstance(data, Mapping) else None
        if not isinstance(raw, Mapping):
            raise BadRequest("decisions answer has no answers")
        answers = {k: _answer(v) for k, v in raw.items() if isinstance(v, Mapping)}
        missing = set(questions) - set(answers)
        if missing:
            raise BadRequest(f"decisions answer lacks {sorted(missing)}")
        usage = data.get("usage") if isinstance(data.get("usage"), Mapping) else {}
        return DecisionResult(
            answers=answers,
            model=str(data.get("model", model)),
            cost_usd=_num(usage.get("cost")),
            elapsed_ms=(time.monotonic() - started) * 1000,
            input_tokens=int(usage.get("input_tokens") or 0),
        )

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
