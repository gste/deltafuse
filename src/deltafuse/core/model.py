"""One model of a Change (3.4 П10, М2 of the idea audit): every kind a Worker writes, defined once.

Until 3.4 a kind was defined in nine to fourteen places - its schema, a descriptor of the Artifact
Writer, the codec's key order, the validator's synonym hints, the Writer's reference checks, the
gate's checks, the change.yaml index, the step that may write it, the skill's JSON example, the
contract's table of fields, a template nobody read. The definitions drifted apart.

A kind here is a name, the place of its file, who gives its id, the gate until which it is written
(`until`), whether it has a prose body, and its fields. A field is a name, a type, an owner
(`worker` or `core`), an instruction line, and where needed its own `until`. From this one
definition come the kind's schema in `process/schemas/` (generated: a test compares the files), the
place of its file for the Writer, the leash and the phases, and - in later steps - the Writer's
checks, its refusal and the form `next` hands out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CHANGE_ID = re.compile(r"^CHG-[0-9]{3,}(-[a-z0-9-]+)?$")
CHANGE_ID_PATTERN = r"^CHG-[0-9]{3,}(-[a-z0-9-]+)?$"
CLAIM_ID_PATTERN = r"^((CR-[0-9]{3,})|([A-Z]{1,3}[0-9]{1,3}))$"
SCHEMA_BASE = "https://deltafuse.dev/schemas/v3"
NESTED = ("Change-nested artifact (V3-FIX-013): it inherits the schema_version of its parent Change artifact and is "
          "validated fail-closed through the Change contract; it carries no schema_version of its own.")


# --- types -----------------------------------------------------------------------------------------


class Type:
    """A field's type: the JSON schema it generates."""

    def schema(self) -> dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class Text(Type):
    min_length: int = 0
    pattern: str | None = None

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": "string"}
        if self.min_length:
            out["minLength"] = self.min_length
        if self.pattern:
            out["pattern"] = self.pattern
        return out


@dataclass(frozen=True)
class Const(Type):
    value: Any

    def schema(self) -> dict[str, Any]:
        return {"const": self.value}


@dataclass(frozen=True)
class Enum(Type):
    values: tuple[Any, ...]

    def schema(self) -> dict[str, Any]:
        return {"enum": list(self.values)}


@dataclass(frozen=True)
class Int(Type):
    minimum: int | None = None

    def schema(self) -> dict[str, Any]:
        return {"type": "integer", **({"minimum": self.minimum} if self.minimum is not None else {})}


@dataclass(frozen=True)
class Nullable(Type):
    of: Type

    def schema(self) -> dict[str, Any]:
        inner = self.of.schema()
        if inner.get("type") == "string" and len(inner) == 1:
            return {"type": ["string", "null"]}
        return {"anyOf": [inner, {"type": "null"}]}


@dataclass(frozen=True)
class ListOf(Type):
    item: Type
    min: int = 0

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": "array"}
        if self.min:
            out["minItems"] = self.min
        out["items"] = self.item.schema()
        return out


@dataclass(frozen=True)
class Obj(Type):
    fields: tuple["F", ...]
    closed: bool = True

    def schema(self) -> dict[str, Any]:
        return _object_schema(self.fields, closed=self.closed)


@dataclass(frozen=True)
class MapOf(Type):
    """A mapping keyed by ids (a claim id) to a value of one type."""

    key_pattern: str
    value: Type

    def schema(self) -> dict[str, Any]:
        return {"type": "object", "propertyNames": {"pattern": self.key_pattern},
                "additionalProperties": self.value.schema()}


@dataclass(frozen=True)
class Raw(Type):
    """A schema written out as is: what a Core-owned field of today's change.yaml holds."""

    value: dict[str, Any]

    def schema(self) -> dict[str, Any]:
        return dict(self.value)


# --- fields and kinds ------------------------------------------------------------------------------


@dataclass(frozen=True)
class F:
    """One field: its name, type, the instruction a Worker reads, and who writes it."""

    name: str
    type: Type
    instruction: str
    owner: str = "worker"  # worker | core
    required: bool = True
    until: str | None = None  # the gate until which it is written, when not the kind's own
    stored: str = "frontmatter"  # frontmatter | heading (a task's title is its body's heading)


def _object_schema(fields: tuple[F, ...], *, closed: bool, title: str | None = None,
                   description: str | None = None) -> dict[str, Any]:
    stored = [f for f in fields if f.stored == "frontmatter"]
    out: dict[str, Any] = {}
    if title:
        out["title"] = title
    if description:
        out["description"] = description
    out["type"] = "object"
    out["additionalProperties"] = not closed if not closed else False
    required = [f.name for f in stored if f.required]
    if required:
        out["required"] = required
    out["properties"] = {f.name: f.type.schema() for f in stored}
    return out


@dataclass(frozen=True)
class Ids:
    """Who gives a kind's id: `single` (one file, no id), `worker` (by a pattern), `core` (numbered)."""

    how: str
    pattern: str | None = None
    template: str | None = None  # `TASK-{n:03d}`: the next free number
    prefix: str = ""  # what every id starts with

    def named(self, ident: str) -> bool:
        return bool(ident) and ident.startswith(self.prefix)


SINGLE = Ids("single")


@dataclass(frozen=True)
class Kind:
    name: str
    place: str  # relative to the Change's directory; `docs/...` (a Decision) relative to the product
    ids: Ids
    until: str | None  # the gate until which the kind is written; None: its own rule (a Decision)
    fields: tuple[F, ...]
    body: bool = False
    title: str = ""
    description: str | None = NESTED
    closed: bool = True  # unknown top-level keys refused
    defs: dict[str, Any] | None = None

    @property
    def in_change(self) -> bool:
        return not self.place.startswith("docs/")

    @property
    def worker_fields(self) -> tuple[F, ...]:
        return tuple(f for f in self.fields if f.owner == "worker")

    def field(self, name: str) -> F | None:
        return next((f for f in self.fields if f.name == name), None)

    def until_of(self, name: str) -> str | None:
        found = self.field(name)
        return (found.until if found is not None and found.until else None) or self.until

    def glob(self) -> str:
        """The place as a glob: `tasks/*.md` for `tasks/{id}.md`."""
        return self.place.replace("{id}", "*")

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"{SCHEMA_BASE}/{self.name}.schema.yaml",
        }
        out.update(_object_schema(self.fields, closed=self.closed, title=self.title, description=self.description))
        if self.defs:
            out["$defs"] = dict(self.defs)
        return out


# --- the kinds of today ----------------------------------------------------------------------------

_STRINGS = ListOf(Text())
_SLICE_ID = r"^SLICE-[0-9]{2,}$"
_TASK_ID = r"^TASK-[0-9]{3,}$"

_DELTA_DEFS = {
    "operation": {"enum": ["none", "add", "modify", "remove", "mixed", "derive", "propose", "supersede", "record"]},
    "projection": {"type": "object", "required": ["operation"], "properties": {
        "operation": {"$ref": "#/$defs/operation"}, "refs": {"type": "array", "items": {"type": "string"}}}},
    "delta": {"type": "object", "additionalProperties": False, "required": [
        "id", "slice", "kind", "summary", "specification", "catalog", "decisions", "tasks", "tests",
        "implementation", "evidence"], "properties": {
        "id": {"type": "string", "pattern": "^DELTA-[0-9]{2,}$"},
        "slice": {"type": "string", "pattern": _SLICE_ID},
        "kind": {"enum": ["requirements", "conformance", "structural", "operational", "mixed"]},
        "summary": {"type": "string"},
        **{name: {"$ref": "#/$defs/projection"} for name in (
            "specification", "catalog", "decisions", "tasks", "tests", "implementation", "evidence")}}},
}

CHANGE = Kind(
    "change", "change.yaml", SINGLE, "analyzed", title="DeltaFuse Change", description=None, defs=_DELTA_DEFS,
    fields=(
        F("schema_version", Const(3), "the Change format", owner="core"),
        F("id", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("title", Text(min_length=1), "one line naming what the Change does"),
        F("framework", Raw({"type": "object", "additionalProperties": False, "required": ["version", "content_hash"],
                            "properties": {"version": {"type": "string"}, "content_hash": {
                                "type": "string", "pattern": "^sha256:[a-fA-F0-9]{64}$"}}}),
          "the framework the Change was opened under", owner="core"),
        F("intent", Enum(("feature", "bugfix", "refactor", "maintenance", "documentation", "unknown")),
          "what the Change is: a feature, a bugfix, ...", required=False, until="intake"),
        F("route", Enum(("code", "docs", "ops")), "what the Change writes: code (default), docs or ops",
          required=False),
        F("risk", Enum(("low", "medium", "high", "critical", "unknown")), "the Worker's view of the risk",
          required=False),
        F("source", Obj((F("request", Text(), "the request file"),
                         F("intake_refs", _STRINGS, "the intake files the request came from", required=False))),
          "where the request came from"),
        F("analysis", Raw({"type": "object", "properties": {"routing": {"type": ["string", "null"]},
                                                             "summary": {"type": ["string", "null"]}}}),
          "pointers to the analysis", required=False),
        F("deltas", Raw({"type": "array", "items": {"$ref": "#/$defs/delta"}}), "the deltas index", owner="core"),
        F("slices", Raw({"type": "array", "items": {"type": "object", "required": ["id", "file"], "properties": {
            "id": {"type": "string", "pattern": _SLICE_ID}, "file": {"type": "string"}}}}), "the slices index",
          owner="core"),
        F("decisions", _STRINGS, "the decisions index", owner="core"),
        F("tasks", _STRINGS, "the tasks index", owner="core"),
        F("verification", Nullable(Text()), "the verification file", owner="core", required=False),
    ),
)

ROUTING = Kind(
    "routing", "routing.yaml", SINGLE, "analyzed", title="DeltaFuse Claim Routing", closed=False,
    description=NESTED,
    fields=(
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("route", Enum(("code", "docs", "ops")), "an echo of change.yaml's route", required=False),
        F("claims", MapOf(CLAIM_ID_PATTERN, Obj((
            F("summary", Text(), "the claim in a line", required=False),
            F("primary_capability", Text(min_length=1), "the capability that owns the claim's behaviour"),
            F("related_capabilities", _STRINGS, "capabilities that only use it; they get no slice and stay "
              "read-only", required=False),
            F("policies", _STRINGS, "policies the claim touches", required=False),
            F("confidence", Enum(("low", "medium", "high", "unknown")), "how sure the routing is",
              required=False),
        ))), "every claim of the request, routed to the capability that owns it"),
    ),
)

SLICE = Kind(
    "slice", "slices/{id}.md", Ids("worker", pattern=_SLICE_ID, prefix="SLICE-"), "analyzed", body=True,
    title="DeltaFuse Slice frontmatter",
    fields=(
        F("id", Text(pattern=_SLICE_ID), "the slice's id", owner="core"),
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("title", Text(min_length=1), "one line naming the slice"),
        F("primary_capability", Text(min_length=1), "the capability whose claims this slice groups"),
        F("related_capabilities", _STRINGS, "capabilities it only uses", required=False),
        F("policies", _STRINGS, "policies it touches", required=False),
        F("spec_refs", _STRINGS, "the specification files it is specified in", required=False),
        F("claims", ListOf(Text(pattern=CLAIM_ID_PATTERN), min=1), "the claims it groups"),
        F("depends_on", ListOf(Text(pattern=_SLICE_ID)), "slices it builds on", required=False),
        F("context_budget", Raw({"type": "object", "properties": {"max_tokens": {"type": "integer"},
                                                                   "max_files": {"type": "integer"}}}),
          "the slice's budget", required=False),
    ),
)

SPEC_DELTA = Kind(
    "spec-delta", "spec-delta.md", SINGLE, "specified", body=True, title="DeltaFuse Specification Delta frontmatter",
    fields=(
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("slices", ListOf(Text(pattern=_SLICE_ID)), "the slices specified", required=False),
        F("added", _STRINGS, "requirements added: <spec file>#<anchor>"),
        F("modified", _STRINGS, "requirements modified: <spec file>#<anchor>"),
        F("removed", _STRINGS, "requirements removed: <spec file>#<anchor>"),
    ),
)

TASK = Kind(
    "task", "tasks/{id}.md", Ids("worker", pattern=_TASK_ID, template="TASK-{n:03d}", prefix="TASK-"), "decomposed", body=True,
    title="DeltaFuse Task frontmatter",
    fields=(
        F("id", Text(pattern=_TASK_ID), "the task's id", owner="core"),
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("slice", Text(pattern=_SLICE_ID), "the slice whose requirements this task delivers"),
        F("title", Text(min_length=1), "one line of the task's outcome", stored="heading"),
        F("kind", Enum(("feature", "bugfix", "refactor", "maintenance", "documentation")), "what the task is"),
        F("depends_on", ListOf(Text(pattern=_TASK_ID)), "tasks that must be implemented first"),
        F("requirement_delta", Enum(("none", "added", "modified", "removed", "mixed")),
          "how the task changes the requirements it delivers"),
        F("spec_refs", ListOf(Text(), min=1), "the requirements it delivers: <spec file>#<anchor>"),
        F("design_ref", Nullable(Text()), "the design it follows", required=False),
        F("allowed_paths", _STRINGS, "every file it may write: code and its tests"),
        F("forbidden_paths", _STRINGS, "files it must not write"),
        F("context_budget", Raw({"type": "object", "required": ["max_tokens", "max_files"],
                                 "additionalProperties": False, "properties": {
                                     "max_tokens": {"type": "integer", "minimum": 1},
                                     "max_files": {"type": "integer", "minimum": 1}}}),
          "the product's context budget", owner="core"),
    ),
)

DECISION = Kind(
    "decision", "docs/decisions/{id}.md", Ids("core", pattern=r"^DEC-[0-9]{4,}$", template="DEC-{n:04d}", prefix="DEC-"), None,
    body=True, title="DeltaFuse Decision Record frontmatter",
    fields=(
        F("id", Text(pattern=r"^DEC-[0-9]{4,}$"), "the Decision's id", owner="core"),
        F("title", Text(min_length=1), "one line naming what is decided"),
        F("kind", Enum(("product", "architecture", "integration", "policy", "operational")), "what it decides"),
        F("status", Enum(("proposed", "accepted", "rejected", "superseded")), "the human's verdict", owner="core"),
        F("owner", Text(min_length=1), "who decides it"),
        F("date", Raw({"type": "string", "format": "date"}), "when it was proposed", required=False),
        F("change", Raw({"anyOf": [{"type": "string", "pattern": CHANGE_ID_PATTERN}, {"type": "null"}]}),
          "the Change that proposed it", owner="core", required=False),
        F("affects", Raw({"type": "object", "required": ["capabilities", "spec_refs"], "properties": {
            "capabilities": {"type": "array", "items": {"type": "string"}},
            "spec_refs": {"type": "array", "items": {"type": "string"}}}}), "what it affects"),
        F("supersedes", Nullable(Text()), "the Decision it replaces", required=False),
        F("superseded_by", Nullable(Text()), "the Decision that replaced it", required=False),
    ),
)

KINDS: dict[str, Kind] = {k.name: k for k in (CHANGE, ROUTING, SLICE, SPEC_DELTA, TASK, DECISION)}
# Written by the Core alone (evidence, coverage, the catalogue, the lock): their schemas stay hand-written.
CORE_KINDS = ("evidence", "coverage", "capability", "lock")
# What a step writes in its Change's directory besides its kinds: prose no kind defines.
STEP_PROSE: dict[str, tuple[str, ...]] = {"intake": ("request.md",), "analyzed": ("analysis.md",)}


# --- places ---------------------------------------------------------------------------------------


def place_of(kind: str, ident: str | None = None) -> str:
    """Where a kind's file lies: relative to its Change, or (a Decision) to the product."""
    spec = KINDS[kind]
    if "{id}" in spec.place:
        if not ident:
            raise ValueError(f"a {kind} is named by its id")
        return spec.place.replace("{id}", ident)
    return spec.place


def path_of(kind: str, change_dir: Path, root: Path, ident: str | None = None) -> Path:
    rel = place_of(kind, ident)
    return (change_dir if KINDS[kind].in_change else root) / rel


def _match(pattern: str, rel: str) -> str | None:
    """The id a place pattern gives `rel`, '' for a single file, None when it is not the place."""
    if "{id}" not in pattern:
        return "" if rel == pattern else None
    head, tail = pattern.split("{id}", 1)
    if rel.startswith(head) and rel.endswith(tail) and len(rel) > len(head) + len(tail):
        ident = rel[len(head):len(rel) - len(tail)]
        return ident if "/" not in ident else None
    return None


def kind_in_change(rel: str) -> tuple[str, str] | None:
    """(kind, id) of a file of a Change, by its path relative to the Change's directory."""
    for spec in KINDS.values():
        if spec.in_change:
            ident = _match(spec.place, rel)
            if ident is not None:
                return spec.name, ident
    return None


def place_error(kind: str, rel: str) -> str | None:
    """None when `rel` (relative to the Change, or for a Decision to docs/decisions) is where the kind lies."""
    spec = KINDS.get(kind)
    if spec is None:
        return None
    place = spec.place if spec.in_change else spec.place.rsplit("/", 1)[1]
    ident = _match(place, rel)
    if ident is not None and (ident == "" or spec.ids.named(ident)):
        return None
    return f"'{rel}' is not where a {kind} lies (expected {spec.glob()})"


def kind_of_product_path(rel: str) -> str | None:
    """The Worker kind of a product-relative path (`docs/changes/<CHG>/tasks/TASK-001.md`), or None."""
    parts = rel.replace("\\", "/").strip("/").split("/")
    for spec in KINDS.values():
        ident = None if spec.in_change else _match(spec.place, "/".join(parts))
        if ident and spec.ids.named(ident):
            return spec.name
    if len(parts) < 4 or parts[:2] != ["docs", "changes"]:
        return None
    found = kind_in_change("/".join(parts[3:]))
    return found[0] if found else None


def change_files(gate: str) -> tuple[str, ...]:
    """The globs of a Change's directory a step writes: the places of the kinds written until its gate."""
    globs = [spec.glob() for spec in KINDS.values() if spec.in_change and spec.until == gate]
    return tuple(dict.fromkeys([*globs, *STEP_PROSE.get(gate, ())]))


def worker_files(change_dir: Path) -> list[Path]:
    """The files of a Change that are Worker kinds, as they lie now."""
    found: list[Path] = []
    for spec in KINDS.values():
        if not spec.in_change:
            continue
        if "{id}" in spec.place:
            found += sorted(change_dir.glob(spec.glob()))
        elif (change_dir / spec.place).is_file():
            found.append(change_dir / spec.place)
    return found


# --- schemas ---------------------------------------------------------------------------------------

SCHEMA_HEADER = ("# Generated from src/deltafuse/core/model.py (3.4 П10): the one definition of this kind.\n"
                 "# Do not edit; tests/unit/test_model_schemas.py regenerates it with DELTAFUSE_UPDATE_SCHEMAS=1.\n")


def render_schema(kind: str) -> str:
    return SCHEMA_HEADER + yaml.safe_dump(KINDS[kind].schema(), sort_keys=False, allow_unicode=True, width=110)


__all__ = [
    "CHANGE_ID", "CORE_KINDS", "F", "KINDS", "Kind", "change_files", "kind_in_change", "kind_of_product_path",
    "path_of", "place_of", "render_schema", "worker_files",
]
