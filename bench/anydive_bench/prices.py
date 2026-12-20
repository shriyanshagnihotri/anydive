"""Price table for cost reporting (C-11 ``cost_usd``). Prices live in ``bench/prices.yaml``.

Cost of one model call, in USD, with prices per million tokens:

    (input_tokens - cached_tokens) * input + cached_tokens * cached_input + output_tokens * output

``input_tokens`` counts every input token including the cached ones (ADR-0006). Every report
prints the table's ``as_of`` date and source next to the costs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from anydive_bench.tasks import BENCH_DIR

DEFAULT_PRICES = BENCH_DIR / "prices.yaml"
PER = 1_000_000


class PriceError(ValueError):
    """The price table is malformed."""


@dataclass(frozen=True, slots=True)
class Price:
    """USD per million tokens."""

    input: float
    cached_input: float
    output: float
    verified: bool = True


@dataclass(frozen=True, slots=True)
class PriceTable:
    """Prices by model reference ``provider:model``, with the date they were read."""

    as_of: str
    source: str
    models: Mapping[str, Price]

    def cost(
        self, ref: str, input_tokens: int, cached_tokens: int, output_tokens: int
    ) -> float | None:
        """USD for one call, or None when the model is not in the table."""
        price = self.models.get(ref)
        if price is None:
            return None
        cached = min(cached_tokens, input_tokens)
        return (
            (input_tokens - cached) * price.input
            + cached * price.cached_input
            + output_tokens * price.output
        ) / PER


def parse_prices(raw: object) -> PriceTable:
    """Build a table from parsed YAML."""
    if not isinstance(raw, Mapping) or "as_of" not in raw or "models" not in raw:
        raise PriceError("price table needs as_of and models")
    models: dict[str, Price] = {}
    for ref, p in raw["models"].items():
        if ":" not in ref:
            raise PriceError(f"model {ref} must be provider:model")
        try:
            price = Price(
                input=float(p["input"]),
                cached_input=float(p.get("cached_input", p["input"])),
                output=float(p["output"]),
                verified=bool(p.get("verified", True)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PriceError(f"bad price for {ref}: {exc}") from exc
        if min(price.input, price.cached_input, price.output) < 0:
            raise PriceError(f"negative price for {ref}")
        models[ref] = price
    return PriceTable(as_of=str(raw["as_of"]), source=str(raw.get("source", "")), models=models)


def load_prices(path: Path = DEFAULT_PRICES) -> PriceTable:
    """Read the price table file."""
    return parse_prices(yaml.safe_load(path.read_text(encoding="utf-8")))
