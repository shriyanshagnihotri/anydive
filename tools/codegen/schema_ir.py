"""Read proto/schemas into a small, language-neutral IR (A-1.2).

The generator understands a deliberate subset of JSON Schema and fails loudly on anything else:

- a definition with a ``title`` is a named type: an object (struct) or a string ``enum``;
- a definition without a title (e.g. ``Id``, ``Micros``) is inlined as its primitive;
- property schemas: ``$ref``, integer, number, boolean, string, array of X,
  object with ``additionalProperties`` X (map), object without properties (raw JSON);
- a union is an ``allOf`` item of the form
  ``{"if": {"properties": {D: {"const": V}}, "required": [D]},
     "then": {"properties": {P: {"$ref": T}}}}``
  meaning: when field D equals V, field P has type T. Other allOf/if/oneOf items are
  validation-only and ignored here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urljoin

BASE = "https://anydive.invalid/proto/"


class SchemaError(Exception):
    """The schema uses a construct the generator does not support."""


@dataclass(frozen=True)
class TypeRef:
    """kind: int, float, bool, str, raw, named, list, map."""

    kind: str
    name: str = ""
    item: TypeRef | None = None


@dataclass(frozen=True)
class Field:
    json_name: str
    type: TypeRef
    required: bool
    description: str


@dataclass(frozen=True)
class Union:
    discriminator: str
    payload: str
    variants: tuple[tuple[str, str], ...]  # (discriminator value, named type)


@dataclass
class Named:
    name: str
    kind: str  # object | enum
    description: str
    fields: list[Field] = field(default_factory=list)
    values: list[str] = field(default_factory=list)
    unions: list[Union] = field(default_factory=list)
    source: str = ""


@dataclass
class IR:
    version: str
    types: dict[str, Named]

    def sorted(self) -> list[Named]:
        return [self.types[k] for k in sorted(self.types)]


def _load(schema_dir: Path) -> dict[str, Any]:
    docs: dict[str, Any] = {}
    for path in sorted(schema_dir.rglob("*.schema.json")):
        with path.open(encoding="utf-8") as f:
            doc = json.load(f)
        docs[doc["$id"]] = doc
    return docs


class _Reader:
    def __init__(self, docs: dict[str, Any]) -> None:
        self.docs = docs
        self.types: dict[str, Named] = {}
        self.pending: list[tuple[str, str, Any]] = []  # (base uri, title, schema)

    def resolve(self, base: str, ref: str) -> tuple[str, Any]:
        """Return (document uri, schema) for a $ref relative to base."""
        url, frag = urldefrag(urljoin(base, ref))
        if url not in self.docs:
            raise SchemaError(f"unresolved $ref {ref} from {base}")
        node = self.docs[url]
        for part in [p for p in frag.split("/") if p]:
            node = node[part]
        return url, node

    def type_of(self, base: str, s: dict[str, Any], where: str) -> TypeRef:
        if "$ref" in s:
            url, target = self.resolve(base, s["$ref"])
            if "title" in target:
                self.declare(url, target)
                return TypeRef("named", target["title"])
            return self.type_of(url, target, where)
        t = s.get("type")
        if "enum" in s:
            raise SchemaError(f"{where}: inline enum; give it a titled $defs entry")
        if t == "integer":
            return TypeRef("int")
        if t == "number":
            return TypeRef("float")
        if t == "boolean":
            return TypeRef("bool")
        if t == "string":
            return TypeRef("str")
        if t == "array":
            return TypeRef("list", item=self.type_of(base, s["items"], where + "[]"))
        if t == "object":
            if "properties" in s:
                raise SchemaError(f"{where}: inline object; give it a titled $defs entry")
            ap = s.get("additionalProperties")
            if isinstance(ap, dict):
                return TypeRef("map", item=self.type_of(base, ap, where + "{}"))
            return TypeRef("raw")
        raise SchemaError(f"{where}: unsupported schema {json.dumps(s)[:120]}")

    def declare(self, base: str, s: dict[str, Any]) -> None:
        title = s["title"]
        if title in self.types:
            existing = self.types[title].source
            if existing != base + "#" + title:
                raise SchemaError(f"duplicate type name {title} ({existing}, {base})")
            return
        named = Named(title, "", s.get("description", ""), source=base + "#" + title)
        self.types[title] = named
        if "enum" in s:
            if s.get("type") != "string":
                raise SchemaError(f"{title}: only string enums are supported")
            named.kind = "enum"
            named.values = list(s["enum"])
            return
        if s.get("type") != "object":
            raise SchemaError(f"{title}: titled types must be objects or string enums")
        named.kind = "object"
        required = set(s.get("required", []))
        for name, ps in s.get("properties", {}).items():
            ref = self.type_of(base, ps, f"{title}.{name}")
            desc = ps.get("description", "")
            if not desc and "$ref" in ps:
                _, target = self.resolve(base, ps["$ref"])
                if "title" not in target:
                    desc = target.get("description", "")
            named.fields.append(Field(name, ref, name in required, desc))
        named.unions = self.unions(base, s, title)

    def unions(self, base: str, s: dict[str, Any], title: str) -> list[Union]:
        found: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for item in s.get("allOf", []):
            cond, then = item.get("if", {}), item.get("then", {})
            props = cond.get("properties", {})
            tprops = then.get("properties", {})
            if len(props) != 1 or len(tprops) != 1 or set(then) != {"properties"}:
                continue
            (disc, dschema), (payload, pschema) = (
                next(iter(props.items())),
                next(iter(tprops.items())),
            )
            if set(dschema) != {"const"} or set(pschema) != {"$ref"}:
                continue
            url, target = self.resolve(base, pschema["$ref"])
            if "title" not in target:
                raise SchemaError(f"{title}: union variant {pschema['$ref']} has no title")
            self.declare(url, target)
            found.setdefault((disc, payload), []).append((dschema["const"], target["title"]))
        return [Union(d, p, tuple(v)) for (d, p), v in found.items()]

    def run(self) -> None:
        for uri in sorted(self.docs):
            doc = self.docs[uri]
            if "type" in doc and "title" in doc:
                self.declare(uri, doc)
            for _name, d in sorted(doc.get("$defs", {}).items()):
                if "title" in d:
                    self.declare(uri, d)


def read(proto_dir: Path) -> IR:
    """Read proto/ into the IR, checking every schema's version stamp."""
    version = (proto_dir / "VERSION").read_text(encoding="utf-8").strip()
    docs = _load(proto_dir / "schemas")
    for uri, doc in docs.items():
        if doc.get("x-anydive-version") != version:
            raise SchemaError(f"{uri}: x-anydive-version differs from proto/VERSION {version}")
    r = _Reader(docs)
    r.run()
    for named in r.types.values():
        for u in named.unions:
            fmap = {f.json_name: f for f in named.fields}
            if u.discriminator not in fmap or u.payload not in fmap:
                raise SchemaError(f"{named.name}: union fields missing")
            dt = fmap[u.discriminator].type
            if dt.kind != "named" or r.types[dt.name].kind != "enum":
                raise SchemaError(f"{named.name}.{u.discriminator}: discriminator must be an enum")
            if fmap[u.payload].type.kind != "raw":
                raise SchemaError(f"{named.name}.{u.payload}: union payload must be a raw object")
    return IR(version, r.types)
