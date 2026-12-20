"""``RuleRouter``: the C-6 ``Router`` that picks a C-9 role's model per step (A-6.3).

Rules, in order, for a planning step (``role == "planner"``):

1. After any failed result in ``last_results``, or when ``hints["retries"]`` is above zero, use
   the planner model (fall back to the strongest configured model after a failure).
2. When ``hints["kind"] == "easy"``, or ``hints["budget_left_usd"]`` is below ``low_budget_usd``,
   use the ``easy`` model, if it has every capability the step needs and is served by the
   planner's provider (the loop swaps the model id only, not the provider), or by any provider
   with ``easy_any_provider`` (the planner is a ``RoutedPlanner`` holding both, A-6.7).
3. Otherwise the planner model.

For any other role the configured model is used when it has that role's capabilities; else the
planner model when it has them; else the Claude fallback of C-9. A model missing a required
capability is never chosen; one the registry does not list is chosen only when it is the
configured planner itself. ``choose`` is pure: the registry is read once at construction.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from anydive.config import CLAUDE_FALLBACK, ModelRef
from anydive.interfaces import ModelChoice, StepContext
from anydive.proto import ResultStatus
from anydive.providers.registry import ROLE_NEEDS, Capability, Registry

__all__ = ["RuleRouter"]

_FAILED: Final = frozenset({ResultStatus.FAILED, ResultStatus.REJECTED})


class RuleRouter:
    """Rules over the step context; see the module docstring."""

    def __init__(
        self,
        models: Mapping[str, str | ModelRef],
        registry: Registry,
        *,
        low_budget_usd: float = 0.05,
        easy_any_provider: bool = False,
    ) -> None:
        if "planner" not in models:
            raise ValueError("RuleRouter needs a planner model")
        self._models = {role: ModelRef.parse(str(ref)) for role, ref in models.items()}
        self._registry = registry
        self._low_budget = low_budget_usd
        self._easy_any_provider = easy_any_provider
        self._planner = self._models["planner"]

    def choose(self, step: StepContext) -> ModelChoice:
        """The model for this step. Pure: no I/O."""
        if step.role != "planner":
            return self._for_role(step.role)
        planner = self._choice("planner", self._planner)
        if _failed(step) or _int(step.hints.get("retries")) > 0:
            return planner
        budget = _float(step.hints.get("budget_left_usd"))
        wants_easy = step.hints.get("kind") == "easy" or (
            budget is not None and budget < self._low_budget
        )
        easy = self._models.get("easy")
        if (
            wants_easy
            and easy is not None
            and (self._easy_any_provider or easy.provider == self._planner.provider)
            and self._capable(easy, ROLE_NEEDS["planner"])
        ):
            return self._choice("easy", easy)
        return planner

    def _for_role(self, role: str) -> ModelChoice:
        needs = ROLE_NEEDS.get(role, ROLE_NEEDS["planner"])
        configured = self._models.get(role)
        if configured is not None and self._capable(configured, needs):
            return self._choice(role, configured)
        if self._capable(self._planner, needs):
            return self._choice(role, self._planner)
        fallback = ModelRef.parse(CLAUDE_FALLBACK.get(role, CLAUDE_FALLBACK["planner"]))
        return self._choice(role, fallback)

    def _capable(self, ref: ModelRef, needs: Iterable[Capability]) -> bool:
        info = self._registry.get(ref)
        if info is None:
            return ref == self._planner
        return info.enabled and info.has(needs)

    @staticmethod
    def _choice(role: str, ref: ModelRef) -> ModelChoice:
        return ModelChoice(role=role, provider=ref.provider, model=ref.model)


def _failed(step: StepContext) -> bool:
    return any(r.status in _FAILED for r in step.last_results)


def _int(value: str | None) -> int:
    try:
        return int(value) if value is not None else 0
    except ValueError:
        return 0


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
