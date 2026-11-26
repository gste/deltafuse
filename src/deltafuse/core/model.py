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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CHANGE_ID_PATTERN = r"^CHG-[0-9]{3,}(-[a-z0-9-]+)?$"
CHANGE_ID = re.compile(CHANGE_ID_PATTERN)
CLAIM_ID_PATTERN = r"^CR-[0-9]{3,}$"
CLAIM_KINDS = ("observation", "expectation", "constraint", "hypothesis")
SCHEMA_BASE = "https://deltafuse.dev/schemas/v3"
NESTED = ("Change-nested artifact (V3-FIX-013): it inherits the schema_version of its parent Change artifact and is "
          "validated fail-closed through the Change contract; it carries no schema_version of its own.")


# --- the Change's id: the Core gives it (3.4 П6, section 4) -------------------------------------------

# Cyrillic to Latin by GOST 7.79-2000 system B, without its apostrophes (they would split a word).
_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh", "з": "z", "и": "i",
    "й": "j", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "x", "ц": "cz", "ч": "ch", "ш": "sh", "щ": "shh", "ъ": "", "ы": "y", "ь": "",
    "э": "e", "ю": "yu", "я": "ya", "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
}
ID_WORDS, ID_WORDS_MAX = 4, 32


def id_words(title: str) -> str:
    """The words of a Change id from its title: lower case, Cyrillic transliterated, every run of anything but
    `[a-z0-9]` one hyphen; the first four words, at most 32 characters; `change` when none is left."""
    text = "".join(_TRANSLIT.get(ch, ch) for ch in str(title or "").lower())
    words = [w for w in re.split(r"[^a-z0-9]+", text) if w]
    out: list[str] = []
    for word in words[:ID_WORDS]:
        if len("-".join([*out, word])) > ID_WORDS_MAX:
            break
        out.append(word)
    if not out and words:
        out = [words[0][:ID_WORDS_MAX]]
    return "-".join(out) or "change"


def new_change_id(title: str, taken: set[str] | frozenset[str] = frozenset(), *, today: str | None = None) -> str:
    """`CHG-<yyyymmdd>-<words>-<4 hex>` (owner's decision 2): the UTC date, the title's words, four random hex
    digits; drawn again while the id is *taken* in the tree. Two branches meet the same id one time in 65 536
    for two Changes of one day and one title - a git conflict on its directory, and `check`'s finding."""
    import secrets
    from datetime import datetime, timezone

    day = today or datetime.now(timezone.utc).strftime("%Y%m%d")
    words = id_words(title)
    while True:
        change_id = f"CHG-{day}-{words}-{secrets.token_hex(2)}"
        if change_id not in taken:
            assert CHANGE_ID.match(change_id), change_id
            return change_id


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
    # Where the Core reads a Worker field (`core/<module>.py:<function>`); a field nobody reads is not
    # asked of the Worker (3.4 П10 step 5, tests/unit/test_model_schemas.py).
    readers: tuple[str, ...] = ()
    # What the Worker sends when it is not what is stored: the Core turns it into the stored form.
    input: Type | None = None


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
_SLICE_ID = r"^[a-z][a-z0-9_-]*(\.[a-z][a-z0-9_-]*)+$"  # a slice is named by its capability
_TASK_ID = r"^TASK-[0-9]{3,}$"

CHANGE = Kind(
    "change", "change.yaml", SINGLE, "analyzed", title="DeltaFuse Change", description=None,
    fields=(
        F("schema_version", Const(3), "the Change format", owner="core"),
        F("id", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("title", Text(min_length=1), "one line naming what the Change does",
          readers=("core/board.py:_card_from_package",)),
        F("intent", Enum(("feature", "bugfix", "refactor", "maintenance", "documentation", "unknown")),
          "what the Change is: a feature, a bugfix, a refactoring, ... - a label for people, no gate reads it",
          required=False, readers=("core/board.py:_card_from_package",)),
        F("route", Enum(("code", "docs", "ops")), "what the Change writes: code (default), docs or ops",
          required=False, readers=("core/context.py:load_change_route",)),
    ),
)

_CLAIM = Obj((
    F("kind", Enum(CLAIM_KINDS), "observation: what is; expectation: what must become true; constraint: what "
      "must stay true; hypothesis: what might be true", readers=("core/analyze.py:claim_trace_warnings",)),
    F("text", Text(min_length=1), "the claim in one sentence, as the source states it",
      readers=("core/model.py:claim_texts",)),
))

REQUEST = Kind(
    "request", "request.md", SINGLE, "intake", body=True, title="DeltaFuse Request frontmatter",
    fields=(
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("sources", ListOf(Text(min_length=1)), "the files the request came from (docs/intake/...)",
          required=False, readers=("core/queue.py:_consumed_intake_refs", "core/archiver.py:intake_moves")),
        F("claims", MapOf(CLAIM_ID_PATTERN, _CLAIM), "every material statement of the request, one claim each; "
          "the Core numbers them CR-001, CR-002, ... in this order", required=False,
          input=ListOf(_CLAIM, min=1), readers=("core/model.py:request_claims",)),
    ),
)

ROUTING = Kind(
    "routing", "routing.yaml", SINGLE, "analyzed", title="DeltaFuse Claim Routing",
    fields=(
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("claims", MapOf(CLAIM_ID_PATTERN, Obj((
            F("primary_capability", Text(min_length=1), "the capability that owns the claim's behaviour",
              readers=("core/analyze.py:_routing_claims",)),
            F("related_capabilities", _STRINGS, "capabilities that only use it; they get no slice and stay "
              "read-only", required=False, readers=("core/ownership.py:routed_capabilities",)),
        ))), "every claim of the request, routed to the capability that owns it",
          readers=("core/analyze.py:_routing_claims",)),
    ),
)

SLICE = Kind(
    "slice", "slices/{id}.md", Ids("capability", pattern=_SLICE_ID), "analyzed", body=True,
    title="DeltaFuse Slice frontmatter",
    fields=(
        F("id", Text(pattern=_SLICE_ID), "the primary capability whose claims the slice groups", owner="core"),
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("claims", ListOf(Text(pattern=CLAIM_ID_PATTERN), min=1), "the claims routed to the capability as primary",
          owner="core"),
        F("spec_refs", _STRINGS, "the specification files the slice is specified in (default: the capability's "
          "`spec` in the catalogue)", required=False, readers=("core/analyze.py:load_slice_records",)),
    ),
)

# 3.4 П10 (section 2.4): what the specification gains or loses is computed by the Core (the difference of
# its sections, core/spec_acceptance.py); spec-delta.md is the prose the human reads with it, one section
# `## <capability>` per slice. A write names its slice and replaces that section alone.
SPEC_DELTA = Kind(
    "spec-delta", "spec-delta.md", Ids("section", pattern=_SLICE_ID), "specified", body=True,
    title="DeltaFuse Specification Delta frontmatter",
    fields=(
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
    ),
)

TASK = Kind(
    "task", "tasks/{id}.md", Ids("worker", pattern=_TASK_ID, template="TASK-{n:03d}", prefix="TASK-"), "decomposed",
    body=True, title="DeltaFuse Task frontmatter",
    fields=(
        F("id", Text(pattern=_TASK_ID), "the task's id", owner="core"),
        F("change", Text(pattern=CHANGE_ID_PATTERN), "the Change's id", owner="core"),
        F("slice", Text(pattern=_SLICE_ID), "the slice (its capability) whose requirements this task delivers",
          readers=("core/analyze.py:_slice_tasks",)),
        F("title", Text(min_length=1), "one line of the task's outcome", readers=("core/gates.py:_declare_instruction",)),
        F("depends_on", ListOf(Text(pattern=_TASK_ID)), "tasks that must be implemented first",
          readers=("core/gates.py:_ordered_tasks",)),
        F("requirement_delta", Enum(("none", "changes", "preserves")),
          "changes: it delivers a requirement this Change adds or modifies (Red, then Green); none: the requirement "
          "stands - its Red fails before the fix, or already passes and guards it; preserves: the behaviour stays, "
          "the product changes (a refactoring, a dependency) - no new test, the whole suite before and after",
          readers=("core/gates.py:_declared_contradiction", "core/gates.py:_implemented_preserves")),
        F("spec_refs", ListOf(Text(), min=1), "the requirements it delivers: <spec file>#<anchor>",
          readers=("core/context.py:validate_task_context_budget",)),
        F("allowed_paths", _STRINGS, "every file it may write: code and its tests",
          readers=("core/writeset.py:_task_lists",)),
    ),
)

DECISION = Kind(
    "decision", "docs/decisions/{id}.md", Ids("core", pattern=r"^DEC-[0-9]{4,}$", template="DEC-{n:04d}", prefix="DEC-"),
    None, body=True, title="DeltaFuse Decision Record frontmatter",
    fields=(
        F("id", Text(pattern=r"^DEC-[0-9]{4,}$"), "the Decision's id", owner="core"),
        F("title", Text(min_length=1), "one line naming what is decided",
          readers=("core/integrity.py:list_proposed_decisions_for_change",)),
        F("status", Enum(("proposed", "accepted", "rejected", "superseded")), "the human's verdict", owner="core"),
        F("answer", Text(min_length=1), "the human's answer (3.4 П5: `decide --decision ... --note`)", owner="core",
          required=False),
        F("change", Raw({"anyOf": [{"type": "string", "pattern": CHANGE_ID_PATTERN}, {"type": "null"}]}),
          "the Change that proposed it", owner="core", required=False),
    ),
)

KINDS: dict[str, Kind] = {k.name: k for k in (CHANGE, REQUEST, ROUTING, SLICE, SPEC_DELTA, TASK, DECISION)}
# Written by the Core alone (evidence, coverage, the catalogue, the lock): their schemas stay hand-written.
CORE_KINDS = ("evidence", "coverage", "capability", "lock")
# What a step writes in its Change's directory besides its kinds: prose no kind defines.
STEP_PROSE: dict[str, tuple[str, ...]] = {"analyzed": ("analysis.md",)}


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


# --- the check at write: references and the owner step ------------------------------------------------


@dataclass(frozen=True)
class Problem:
    """One reason a write is refused: the field's path, and what is wrong with it."""

    path: str
    message: str
    code: str = "missing_reference"  # missing_reference | owner_step | invalid_payload

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


def _valid(values: list[str] | tuple[str, ...] | set[str], limit: int = 40) -> str:
    rows = sorted(str(v) for v in values)
    if not rows:
        return "none"
    return ", ".join(rows[:limit]) + (f", ... ({len(rows)} in all)" if len(rows) > limit else "")


def request_claims(change_dir: Path) -> list[str]:
    """The claims of the Change's request, in order: what routing, slices and coverage refer to (3.4 П10:
    the keys of `claims` in request.md's frontmatter, numbered by the Core - no expression over prose)."""
    return list(request_claim_rows(change_dir))


def spec_difference(change_dir: Path) -> set[str]:
    """The requirements this Change adds or modifies (`<spec file>#<anchor>`, and each file as a whole): the
    difference the Core computes against the sections its `intake` gate recorded (section 2.4); empty
    before Intake closes."""
    from deltafuse.core.spec_acceptance import changed_refs, difference

    return changed_refs(difference(Path(change_dir)))


def slice_claims(change_dir: Path, capability: str) -> list[str]:
    """The claims a slice groups: those routing.yaml routes to its capability as primary, in claim order."""
    routed = _routing(Path(change_dir)) or {}
    return sorted(cid for cid, row in routed.items()
                  if isinstance(row, dict) and row.get("primary_capability") == capability)


def request_sources(change_dir: Path) -> list[str]:
    """The intake files a Change's request came from: request.md's `sources`; a Change archived by an earlier
    Core named them in change.yaml's `source.intake_refs`, and its archive stays as it was."""
    from deltafuse.core.frontmatter import parse_frontmatter

    change_dir = Path(change_dir)
    request = change_dir / "request.md"
    try:
        meta, _ = parse_frontmatter(request.read_text(encoding="utf-8", errors="replace")) if request.is_file() else ({}, "")
    except Exception:  # noqa: BLE001
        meta = {}
    if isinstance(meta, dict) and isinstance(meta.get("sources"), list):
        return [s for s in meta["sources"] if isinstance(s, str)]
    try:
        data = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    source = data.get("source") if isinstance(data, dict) else None
    refs = source.get("intake_refs") if isinstance(source, dict) else None
    return [r for r in refs or [] if isinstance(r, str)]


def request_claim_rows(change_dir: Path) -> dict[str, dict[str, Any]]:
    """Claim id -> {kind, text} from request.md's frontmatter."""
    from deltafuse.core.frontmatter import parse_frontmatter

    request = Path(change_dir) / "request.md"
    if not request.is_file():
        return {}
    try:
        meta, _ = parse_frontmatter(request.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - a broken request has no claims; open.package names the error
        return {}
    claims = meta.get("claims") if isinstance(meta, dict) else None
    if not isinstance(claims, dict):
        return {}
    return {str(k): (v if isinstance(v, dict) else {}) for k, v in claims.items()}


def catalog_capabilities(root: Path) -> dict[str, str] | None:
    """`domain.capability` -> its status (`active` or `draft`) from the catalogue; None without one."""
    from deltafuse.core.integrity import load_capability_catalog

    catalog, errors = load_capability_catalog(Path(root))
    if errors or not isinstance(catalog, dict):
        return None
    out: dict[str, str] = {}
    domains = catalog.get("domains") or {}
    for dname, dobj in domains.items() if isinstance(domains, dict) else []:
        caps = dobj.get("capabilities") if isinstance(dobj, dict) else None
        for cname, cobj in caps.items() if isinstance(caps, dict) else []:
            if isinstance(cobj, dict):
                out[f"{dname}.{cname}"] = str(cobj.get("status") or "active").lower()
    return out


def _metas(directory: Path) -> dict[str, dict[str, Any]]:
    from deltafuse.core.frontmatter import iter_frontmatter

    return {meta["id"]: meta for _, meta in iter_frontmatter(directory) if isinstance(meta.get("id"), str)}


def _change_id(change_dir: Path) -> str | None:
    try:
        data = yaml.safe_load((Path(change_dir) / "change.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    cid = data.get("id") if isinstance(data, dict) else None
    return cid if isinstance(cid, str) else None


def _routing(change_dir: Path) -> dict[str, Any] | None:
    path = change_dir / "routing.yaml"
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return None
    claims = data.get("claims") if isinstance(data, dict) else None
    return claims if isinstance(claims, dict) else None


def reopen_command(gate: str, rel: str) -> str:
    """What the Worker does when a closed step must change (3.4 П5, Н2): it raises an issue; only the human
    returns the Change to the step (`deltafuse return`, named by the halt). The Worker is never shown the
    human's command."""
    from deltafuse.core.gates import GATE_SUBJECT

    row = GATE_SUBJECT.get(gate)
    step = row.step if row is not None else gate
    return (f"if it must change, raise it with `deltafuse issue {rel} --note \"<why>\"` - only the human returns the "
            f"Change to {step.capitalize()}")


def _closed(gate: str) -> str:
    from deltafuse.core.gates import GATE_STEP

    return f"{GATE_STEP.get(gate, gate).capitalize()} closes (its '{gate}' gate is recorded)"


def owner_step_problems(kind: str, held: dict[str, Any], rel: str, old: dict[str, Any] | None,
                        new: dict[str, Any], *, body_changed: bool = False) -> list[Problem]:
    """A field is written while its step is open: the gate it is written until (`until`) is not recorded,
    or a verdict voided it. A Decision is written while it is `proposed`."""
    spec = KINDS[kind]
    if spec.until is None:
        if old is not None and old.get("status") not in (None, "proposed"):
            return [Problem("/", f"the Decision is {old.get('status')!r}: a decided Decision is the human's; propose "
                                 "a new one that names it in 'supersedes'", "owner_step")]
        return []
    if old is None:
        gate = spec.until
        if gate in held:
            return [Problem("/", f"a new {kind} is not written once {_closed(gate)}; "
                                 f"{reopen_command(gate, rel)}", "owner_step")]
        return []
    out: list[Problem] = []
    worker = {f.name for f in spec.worker_fields}
    for name in sorted(worker & (set(old) | set(new))):
        if old.get(name) == new.get(name):
            continue
        gate = spec.until_of(name)
        if gate and gate in held:
            out.append(Problem(f"/{name}", f"{kind} {name} is fixed when {_closed(gate)}; "
                                           f"{reopen_command(gate, rel)}", "owner_step"))
    if body_changed and spec.until in held:
        out.append(Problem("/body", f"the {kind}'s prose is fixed when {_closed(spec.until)}; "
                                    f"{reopen_command(spec.until, rel)}", "owner_step"))
    return out


def _spec_ref_problems(path: str, refs: Any, change_dir: Path, root: Path) -> list[Problem]:
    """A specification file a slice or task cites exists with the anchor it names, or a draft capability
    promises it (`deltafuse capability propose`: Specify writes it later). 3.4 П10 (section 2.9): checked at
    write, no longer at every gate."""
    from deltafuse.core.integrity import draft_spec_files, validate_spec_ref

    out: list[Problem] = []
    drafts = draft_spec_files(root)
    for i, ref in enumerate(refs if isinstance(refs, list) else []):
        if not isinstance(ref, str) or not ref.split("#", 1)[0].strip():
            continue
        problem = validate_spec_ref(ref.strip(), root, drafts=drafts)
        if problem is not None:
            out.append(Problem(f"{path}/{i}", problem))
    return out


def _cycle(tasks: dict[str, dict[str, Any]], start: str) -> list[str] | None:
    """A dependency cycle through `start`, as the ids along it, or None."""
    path: list[str] = []

    def visit(tid: str) -> list[str] | None:
        if tid in path:
            return path[path.index(tid):] + [tid]
        path.append(tid)
        for dep in (tasks.get(tid) or {}).get("depends_on") or []:
            if isinstance(dep, str) and dep in tasks:
                found = visit(dep)
                if found:
                    return found
        path.pop()
        return None

    return visit(start)


def reference_problems(kind: str, change_dir: Path, root: Path, ident: str | None,
                       meta: dict[str, Any]) -> list[Problem]:
    """The links of one artifact into the rest of the Change, with this artifact's new content in place:
    every claim, capability, slice, task and specification file it names exists (section 2.3)."""
    change_dir, root = Path(change_dir), Path(root)
    out: list[Problem] = []
    if kind == "routing":
        claims = meta.get("claims") if isinstance(meta.get("claims"), dict) else {}
        asked = request_claims(change_dir)
        caps = catalog_capabilities(root)
        for cid, row in claims.items():
            if cid not in asked:
                out.append(Problem(f"/claims/{cid}", f"'{cid}' is not a claim of request.md; valid: {_valid(asked)}"))
            if not isinstance(row, dict):
                continue
            named = [("primary_capability", row.get("primary_capability"))]
            named += [(f"related_capabilities/{i}", c) for i, c in enumerate(row.get("related_capabilities") or [])]
            for where, cap in named:
                if not isinstance(cap, str):
                    continue
                if caps is None:
                    out.append(Problem(f"/claims/{cid}/{where}", "docs/spec/_capabilities.yaml is missing or "
                                       "unreadable: the human writes the catalogue of capabilities first"))
                elif cap not in caps:
                    out.append(Problem(f"/claims/{cid}/{where}", f"'{cap}' is not a capability of "
                                       f"docs/spec/_capabilities.yaml; valid: {_valid(caps)}"))
        unrouted = [cid for cid in asked if cid not in claims]
        if unrouted:
            out.append(Problem("/claims", f"every claim of request.md is routed once; not routed: {', '.join(unrouted)}",
                               "invalid_payload"))
    elif kind == "slice":
        routed = _routing(change_dir)
        if routed is None:
            out.append(Problem("/identity", "routing.yaml is not written yet: route the claims first"))
        else:
            primaries = {row.get("primary_capability") for row in routed.values() if isinstance(row, dict)}
            primaries = {p for p in primaries if isinstance(p, str)}
            if ident not in primaries:
                out.append(Problem("/identity", f"'{ident}' is not the primary capability of a routed claim; a "
                                                f"slice is named by its capability; valid: {_valid(primaries)}"))
        out += _spec_ref_problems("/spec_refs", meta.get("spec_refs"), change_dir, root)
    elif kind == "spec-delta":
        slices = sorted(_metas(change_dir / "slices"))
        if ident not in slices:
            out.append(Problem("/identity", f"'{ident}' is not a slice of this Change; spec-delta.md holds one section "
                                            f"per slice, named by its capability; valid: {_valid(slices)}"))
    elif kind == "task":
        slices = _metas(change_dir / "slices")
        own = _change_id(change_dir)
        slices = {k: v for k, v in slices.items() if not own or v.get("change") in (None, own)}
        sid = meta.get("slice")
        if isinstance(sid, str) and sid not in slices:
            out.append(Problem("/slice", f"'{sid}' is not a slice of this Change; valid: {_valid(slices)}"))
        tasks = _metas(change_dir / "tasks")
        if ident:
            tasks[ident] = meta
        for i, dep in enumerate(meta.get("depends_on") or []):
            if isinstance(dep, str) and dep not in tasks:
                out.append(Problem(f"/depends_on/{i}", f"'{dep}' is not a task of this Change; valid: "
                                                       f"{_valid(set(tasks) - {ident})}"))
        if ident:
            cycle = _cycle(tasks, ident)
            if cycle:
                out.append(Problem("/depends_on", f"the tasks depend on each other in a cycle: {' -> '.join(cycle)}",
                                   "invalid_payload"))
        out += _spec_ref_problems("/spec_refs", meta.get("spec_refs"), change_dir, root)
        if meta.get("requirement_delta") == "changes":
            # 3.4 П10, owner's decision 3: `changes` cites a requirement the Change adds or modifies (O2 of
            # the plan: a bugfix that changes no specification has no task that `changes`).
            diff = spec_difference(change_dir)
            refs = [r for r in meta.get("spec_refs") or [] if isinstance(r, str)]
            if not any(r in diff for r in refs):
                shown = sorted(r for r in diff if "#" in r) or sorted(diff)
                out.append(Problem("/requirement_delta", "changes: a spec_ref of the task is a requirement this "
                                   f"Change adds or modifies; none of {', '.join(refs) or 'its spec_refs'} is - "
                                   f"the Change's: {_valid(shown)}; a task that guards what stands is `none`",
                                   "invalid_payload"))
        if meta.get("requirement_delta") == "preserves":
            out += _preserves_problems(change_dir, root, meta)
        out += _task_path_problems(change_dir, root, meta)
    return out


def _preserves_problems(change_dir: Path, root: Path, meta: dict[str, Any]) -> list[Problem]:
    """3.4 П4 (section 2.3): a task that keeps the behaviour changes the product and no test - it lists no test
    path (owner's decision 5) and a product one; it names at least one requirement it keeps, and none this
    Change adds or modifies (that task is `changes`)."""
    from deltafuse.core.product_layout import product_layout

    out: list[Problem] = []
    layout = product_layout(root)
    allowed = [p for p in meta.get("allowed_paths") or [] if isinstance(p, str)]
    tests = [p for p in allowed if layout.is_test(p)]
    if tests:
        out.append(Problem("/allowed_paths", f"preserves: the task keeps every test as it is, so it lists no test "
                           f"path ({', '.join(tests)}); a task that changes a test is `changes` or `none`",
                           "invalid_payload"))
    if not [p for p in allowed if not layout.is_test(p)]:
        out.append(Problem("/allowed_paths", "preserves: the task changes the product - name the product files it "
                           "changes (a source file, a build file)", "invalid_payload"))
    refs = [r for r in meta.get("spec_refs") or [] if isinstance(r, str)]
    if not any("#" in r for r in refs):
        out.append(Problem("/spec_refs", "preserves: name a requirement the task keeps, <spec file>#<anchor>",
                           "invalid_payload"))
    diff = spec_difference(change_dir)
    changed = sorted(r for r in refs if r in diff)
    if changed:
        out.append(Problem("/requirement_delta", f"preserves: {', '.join(changed)} is a requirement this Change adds "
                           "or modifies - the task that delivers it is `changes`", "invalid_payload"))
    return out


def _task_path_problems(change_dir: Path, root: Path, meta: dict[str, Any]) -> list[Problem]:
    """A task's paths: product-relative, what its Change's route writes, within the product's context budget
    (3.4 П10, section 2.9: checked at write, no longer at every gate)."""
    from deltafuse.core.context import (
        code_write_globs,
        is_product_code_path,
        load_change_route,
        product_task_budget,
        task_write_globs,
        validate_paths_against_globs,
        validate_task_context_budget,
    )
    from deltafuse.core.layout import product_path_error

    out: list[Problem] = []
    allowed = [p for p in meta.get("allowed_paths") or [] if isinstance(p, str)]
    for i, raw in enumerate(meta.get("allowed_paths") or []):
        problem = product_path_error(raw) if isinstance(raw, str) else "not a path"
        if problem is not None:
            out.append(Problem(f"/allowed_paths/{i}", f"{problem}. Name each path relative to the product root, "
                                                      "with '/' and without '..'", "invalid_payload"))
    if out:
        return out
    route = load_change_route(change_dir)[0] or "code"
    out += [Problem("/allowed_paths", e, "invalid_payload")
            for e in validate_paths_against_globs(allowed, task_write_globs(route, root), label="allowed_paths")]
    if route in ("docs", "ops"):
        out += [Problem(f"/allowed_paths/{i}", f"a {route} route does not list "
                        f"{' or '.join(code_write_globs(root))} in allowed_paths ('{p}')", "invalid_payload")
                for i, p in enumerate(allowed) if is_product_code_path(p, root)]
    refs = [r for r in meta.get("spec_refs") or [] if isinstance(r, str)]
    out += [Problem("/allowed_paths", e, "invalid_payload")
            for e in validate_task_context_budget(product_task_budget(root), refs, allowed, root)]
    return out


def write_problems(kind: str, change_dir: Path, root: Path, ident: str | None, meta: dict[str, Any],
                   old: dict[str, Any] | None, *, body_changed: bool = False) -> list[Problem]:
    """What refuses one write: the owner step first (nothing else matters once it is closed), then the links."""
    from deltafuse.core import receipts
    from deltafuse.core.gates import fold

    change_dir, root = Path(change_dir), Path(root)
    held: dict[str, Any] = {}
    if (change_dir / "change.yaml").is_file():
        held = fold(change_dir).held
    rel = receipts.rel_to(root, change_dir)
    found = owner_step_problems(kind, held, rel, old, meta, body_changed=body_changed)
    if found:
        return found
    return reference_problems(kind, change_dir, root, ident, meta)


# --- the form: what a Worker fills in, and the refusal ------------------------------------------------


def field_at(kind: str, path: tuple[Any, ...]) -> F | None:
    """The field a JSON path into the kind lands in (`claims/CR-001/primary_capability`)."""
    fields: tuple[F, ...] = KINDS[kind].fields
    found: F | None = None
    t: Type | None = None
    for step in path:
        if t is not None and isinstance(t, MapOf):
            t = t.value
            fields = t.fields if isinstance(t, Obj) else ()
            continue
        if t is not None and isinstance(t, ListOf):
            t = t.item
            fields = t.fields if isinstance(t, Obj) else ()
            continue
        nxt = next((f for f in fields if f.name == step), None)
        if nxt is None:
            return found
        found, t = nxt, nxt.type
        fields = t.fields if isinstance(t, Obj) else ()
    return found


def schema_problems(kind: str, meta: dict[str, Any]) -> list[Problem]:
    """The kind's own schema on the new content: each error by its field's path, with the field's instruction."""
    import jsonschema

    validator = _VALIDATORS.get(kind)
    if validator is None:
        validator = _VALIDATORS[kind] = jsonschema.Draft202012Validator(KINDS[kind].schema())
    out: list[Problem] = []
    for err in sorted(validator.iter_errors(meta), key=lambda e: [str(p) for p in e.path]):
        path = tuple(err.path)
        if err.validator == "required":
            name = str(err.message).split("'")[1] if "'" in str(err.message) else ""
            path = path + (name,)
            where = "/" + "/".join(str(p) for p in path)
            f = field_at(kind, path)
            out.append(Problem(where, f"missing: {f.instruction if f else name}", "invalid_payload"))
            continue
        if err.validator == "additionalProperties":
            extra = [k for k in (err.instance or {}) if isinstance(err.instance, dict)
                     and k not in (err.schema.get("properties") or {})]
            names = ", ".join(err.schema.get("properties") or {})
            for key in extra:
                where = "/" + "/".join(str(p) for p in (*path, key))
                out.append(Problem(where, f"'{key}' is not a field here; the fields: {names}", "invalid_payload"))
            continue
        where = "/" + "/".join(str(p) for p in path) if path else "/"
        f = field_at(kind, path)
        what = f.instruction if f else "the kind's shape"
        if err.validator == "enum":
            what += "; one of: " + ", ".join(str(v) for v in err.validator_value)
        elif err.validator == "type" and isinstance(f.type if f else None, MapOf):
            what += f"; a mapping keyed by id (like {{\"CR-001\": {{...}}}})"
        out.append(Problem(where, f"{what}; got {_shown(err.instance)}", "invalid_payload"))
    return out


_VALIDATORS: dict[str, Any] = {}


def input_problems(f: F, value: Any) -> list[Problem]:
    """A field sent in its input shape (`F.input`), checked against that shape."""
    import jsonschema

    assert f.input is not None
    out: list[Problem] = []
    for err in jsonschema.Draft202012Validator(f.input.schema()).iter_errors(value):
        path = (f.name, *err.path)
        where = "/" + "/".join(str(p) for p in path)
        inner = f.input.item.fields if isinstance(f.input, ListOf) and isinstance(f.input.item, Obj) else ()
        named = next((g for g in inner if path[-1] == g.name), None) if len(path) > 2 else None
        what = (named or f).instruction
        if err.validator == "enum":
            what += "; one of: " + ", ".join(str(v) for v in err.validator_value)
        out.append(Problem(where, f"{what}; got {_shown(err.instance)}", "invalid_payload"))
    return out


def numbered(rows: list[Any]) -> dict[str, Any]:
    """Claims as the Core stores them: CR-001, CR-002, ... in the order the Worker gave them."""
    return {f"CR-{n:03d}": dict(row) for n, row in enumerate(rows, 1)}


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 120 else text[:117] + "..."


def _placeholder(f: F) -> Any:
    t = f.input or (f.type.of if isinstance(f.type, Nullable) else f.type)
    if isinstance(t, ListOf) and isinstance(t.item, Obj):
        return [{g.name: _placeholder(g) for g in t.item.fields if g.owner == "worker"}]
    if isinstance(t, ListOf):
        return [f"<{f.name}>"]  # a list to fill: its values (from `choices` where the form lists them)
    if isinstance(t, Obj):
        return {g.name: _placeholder(g) for g in t.fields if g.owner == "worker"}
    if isinstance(t, MapOf):
        return {}
    return f"<{f.name}>"


def _instructions(fields: tuple[F, ...], into: dict[str, str]) -> dict[str, str]:
    for f in fields:
        if f.owner != "worker":
            continue
        into.setdefault(f.name, f.instruction)
        inner = f.type.value if isinstance(f.type, MapOf) else f.type
        inner = inner.item if isinstance(inner, ListOf) else inner
        if isinstance(inner, Obj):
            _instructions(inner.fields, into)
    return into


def form(kind: str, change_dir: Path, root: Path, *, ident: str | None = None,
         errors: list[Problem] | tuple[Problem, ...] = ()) -> dict[str, Any]:
    """The kind as a Worker fills it in: what the Core knows filled in, the rest a placeholder, the valid
    values listed; with `errors`, the Writer's refusal (section 2.7)."""
    spec = KINDS[kind]
    change_dir, root = Path(change_dir), Path(root)
    fields = {f.name: _placeholder(f) for f in spec.worker_fields}
    choices: dict[str, list[Any]] = {}
    context: dict[str, Any] = {}
    for f in spec.worker_fields:
        t = f.type.of if isinstance(f.type, Nullable) else f.type
        if isinstance(t, Enum):
            choices[f.name] = list(t.values)
    claims = request_claims(change_dir)
    caps = catalog_capabilities(root) or {}
    if kind == "request":
        choices["kind"] = list(CLAIM_KINDS)
    if kind == "routing":
        fields["claims"] = {cid: {"primary_capability": "<capability>", "related_capabilities": []} for cid in claims}
        choices["primary_capability"] = sorted(caps)
        context.update(claim_texts(change_dir))
    elif kind == "slice":
        routed = _routing(change_dir) or {}
        primaries = sorted({r.get("primary_capability") for r in routed.values()
                            if isinstance(r, dict) and isinstance(r.get("primary_capability"), str)})
        choices["identity"] = [p for p in primaries if not (change_dir / "slices" / f"{p}.md").is_file()] or primaries
        if ident:
            context["claims"] = slice_claims(change_dir, ident)
            fields["spec_refs"] = _catalog_spec(root, ident)
    elif kind == "task":
        choices["slice"] = sorted(_metas(change_dir / "slices"))
        choices["depends_on"] = sorted(_metas(change_dir / "tasks"))
        from deltafuse.core.ownership import capability_code_roots

        context.update(_difference_context(change_dir, root, None))
        choices["spec_refs"] = _slice_anchors(change_dir, root)
        roots = capability_code_roots(root)
        context["code_roots"] = {cap: list(roots.get(cap) or []) for cap in choices["slice"]}
    elif kind == "spec-delta":
        choices["identity"] = sorted(_metas(change_dir / "slices"))
        context.update(_difference_context(change_dir, root, ident))
    envelope: dict[str, Any] = {"fields": fields}
    if spec.ids.how != "single":
        if not ident and spec.ids.template and spec.in_change:
            taken = [int(m.group(1)) for m in (re.match(re.escape(spec.ids.prefix) + "([0-9]+)", p.name)
                                               for p in change_dir.glob(spec.glob())) if m]
            ident = spec.ids.template.format(n=max(taken + [0]) + 1)
        envelope = {"identity": ident or (choices.get("identity") or [f"<{spec.name} id>"])[0], **envelope}
    if spec.body:
        envelope["body"] = "<prose>"
    out: dict[str, Any] = {"kind": kind, "input": envelope, "choices": choices, "context": context,
                           "fields": _instructions(spec.fields, {})}
    if errors:
        out["errors"] = [{"path": p.path, "message": p.message} for p in errors]
    return out


def _difference_context(change_dir: Path, root: Path, capability: str | None) -> dict[str, Any]:
    """What the Core computed of the Change's difference so far, and the anchors of the slice's files."""
    from deltafuse.core.integrity import find_spec_anchors
    from deltafuse.core.spec_acceptance import described, difference

    diff = difference(change_dir, root)
    out: dict[str, Any] = {"difference": described(change_dir, diff, root) if diff is not None else []}
    if capability:
        meta = _metas(change_dir / "slices").get(capability) or {}
        refs = [r for r in meta.get("spec_refs") or [] if isinstance(r, str)] or _catalog_spec(root, capability)
        files = list(dict.fromkeys(r.split("#", 1)[0] for r in refs))
        out["spec_files"] = {f: sorted(find_spec_anchors(root / f)) for f in files}
    return out


def _slice_anchors(change_dir: Path, root: Path) -> list[str]:
    """`<file>#<anchor>` of every requirement in the specification files the Change's slices cite."""
    from deltafuse.core.integrity import find_spec_anchors

    files: list[str] = []
    for cap, meta in sorted(_metas(change_dir / "slices").items()):
        refs = [r for r in meta.get("spec_refs") or [] if isinstance(r, str)] or _catalog_spec(root, cap)
        files += [r.split("#", 1)[0] for r in refs if r.split("#", 1)[0] not in files]
    return [f"{f}#{a}" for f in files for a in sorted(find_spec_anchors(root / f))]


def _catalog_spec(root: Path, capability: str) -> list[str]:
    from deltafuse.core.analyze import catalog_spec_refs

    return catalog_spec_refs(root, capability)


def claim_texts(change_dir: Path) -> dict[str, str]:
    """Claim id -> its text, from request.md's frontmatter."""
    return {cid: str(row.get("text") or "") for cid, row in request_claim_rows(change_dir).items()}


# --- schemas ---------------------------------------------------------------------------------------

SCHEMA_HEADER = ("# Generated from src/deltafuse/core/model.py (3.4 П10): the one definition of this kind.\n"
                 "# Do not edit; tests/unit/test_model_schemas.py regenerates it with DELTAFUSE_UPDATE_SCHEMAS=1.\n")


def render_fields_markdown() -> str:
    """The table of kinds and fields the Writer contract shows, generated from the model (one definition)."""
    def names(fields: tuple[F, ...], owner: str) -> list[str]:
        out: list[str] = []
        for f in fields:
            inner = f.type.value if isinstance(f.type, MapOf) else f.type
            inner = inner.item if isinstance(inner, ListOf) else inner
            if f.owner == owner:
                out.append(f"`{f.name}`" + (f" (until `{f.until}`)" if f.until else ""))
            if isinstance(inner, Obj) and f.owner == "worker":
                out += [f"`{f.name}.{g.name}`" for g in inner.fields if g.owner == owner]
        return out

    rows = ["| kind | file | written until | Worker fields | Core fields |", "|---|---|---|---|---|"]
    for spec in KINDS.values():
        worker = names(spec.fields, "worker") + (["body"] if spec.body else [])
        rows.append(f"| `{spec.name}` | `{spec.place}` | {f'`{spec.until}`' if spec.until else 'while proposed'} | "
                    f"{', '.join(worker) or '-'} | {', '.join(names(spec.fields, 'core')) or '-'} |")
    return "\n".join(rows) + "\n"


def render_schema(kind: str) -> str:
    return SCHEMA_HEADER + yaml.safe_dump(KINDS[kind].schema(), sort_keys=False, allow_unicode=True, width=110)


__all__ = [
    "CHANGE_ID", "CORE_KINDS", "F", "KINDS", "Kind", "Problem", "change_files", "field_at", "form",
    "kind_in_change", "kind_of_product_path", "path_of", "place_of", "reference_problems", "render_schema",
    "schema_problems", "worker_files", "write_problems",
]
