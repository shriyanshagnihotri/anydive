"""Validate C-1 envelopes against proto/schemas with jsonschema."""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

BASE = "https://anydive.invalid/proto/"


def proto_dir() -> Path:
    """proto/ of this checkout, or $ANYDIVE_PROTO_DIR."""
    env = os.environ.get("ANYDIVE_PROTO_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "proto"


@cache
def _validator(rel: str) -> Draft202012Validator:
    docs: dict[str, Any] = {}
    for path in sorted((proto_dir() / "schemas").rglob("*.schema.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        docs[doc["$id"]] = doc
    registry: Registry = Registry().with_resources(
        (k, Resource.from_contents(v)) for k, v in docs.items()
    )
    return Draft202012Validator(docs[BASE + rel], registry=registry)


def envelope_errors(message: Any) -> list[str]:
    """Schema violations of one C-1 message, as short strings (empty when valid)."""
    out = []
    for err in _validator("envelope.schema.json").iter_errors(message):
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        out.append(f"{where}: {err.message}")
    return out


def proto_version() -> str:
    """The contract version from proto/VERSION."""
    return (proto_dir() / "VERSION").read_text(encoding="utf-8").strip()
