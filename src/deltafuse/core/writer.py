"""The Artifact Writer (3.4 П10, М3 of the idea audit): one file, then one `write` record.

`deltafuse artifact write --kind <kind> --change <dir> --input <file.json>` takes
`{"identity"?, "fields": {...}, "body"?}`. Under the product's mutation lock the Writer folds the Change's
journal, takes the kind and the place of its file from core/model.py (the Worker never names a path),
reads what is on disk, lays the fields sent over it, checks the Change with the new content in place
(the kind's schema, the references, the step that owns the kind - core/model.py), serialises it in the
model's order, replaces the file atomically and appends one `write` record to the Change's
`receipts.jsonl` naming the file and its digest.

Nothing else: no transaction journal, no request id, no recovery. The same write twice is a no-op (no
record); a write cut between the file and its record is finished by running it again (the record only).
A file whose bytes are not the ones the last record names was edited by hand: a partial write onto it is
refused, the Worker sends every field of the kind (owner's decision 7).

Exit codes: 0 written or no-op; 1 refused (the kind's form with the errors by field); 2 cannot run (no
product, the pin, a damaged journal, the Change closed).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from deltafuse.core import model, receipts
from deltafuse.core.model import KINDS, Problem

CHANGE_ID = model.CHANGE_ID
# Files `deltafuse new` writes before any record: the Core's, not a hand edit.
_SCAFFOLDED = ("change.yaml", "request.md")
# Audit 2026-11-16 (df-evidence #11): the Worker raised its own task's budget to 10 million tokens.
_CORE_FIELD = {
    "context_budget": "context_budget is the Core's: a task's budget is the product's `context` budget, set in "
                      ".deltafuse/config.yaml by the human, not by the task. Leave the field out; if the task does "
                      "not fit the budget, split it",
}


class WriterError(Exception):
    """The write cannot run at all (exit 2)."""

    def __init__(self, message: str, code: str = "cannot_write") -> None:
        super().__init__(message)
        self.code = code


class Refused(Exception):
    """The write is refused (exit 1); `form` is the kind's form with the errors by field."""

    def __init__(self, kind: str | None, problems: list[Problem], form: dict[str, Any] | None = None) -> None:
        super().__init__("; ".join(str(p) for p in problems))
        self.kind = kind
        self.problems = problems
        self.form = form or {}


def named_change_dir(change_dir: Path) -> Path:
    """The Change directory `--change` means, also when it was given as the Change id alone.

    Gemma 31B shakedowns cls-g31s-m02 and cls-g31s3-m02 (2026-10-04/05) passed the id instead of
    `docs/changes/<id>`; told the Change "cannot be read", the Worker rewrote change.yaml by hand.
    """
    path = Path(change_dir).resolve()
    if (path / "change.yaml").is_file():
        return path
    name = Path(change_dir).name
    if len(Path(change_dir).parts) != 1 or not CHANGE_ID.match(name):
        return path
    from deltafuse.core.artifact_lock import resolve_product_root
    from deltafuse.core.queue import changes_dir

    try:
        root = resolve_product_root(path)
    except Exception:  # noqa: BLE001 - not inside a product: the caller's error stands
        return path
    changes = changes_dir(root)
    if (changes / name / "change.yaml").is_file():
        return changes / name
    found = [p.parent for p in changes.glob(f"{name}-*/change.yaml")]
    return found[0] if len(found) == 1 else path


def split_envelope(raw: Any) -> tuple[str | None, dict[str, Any], str | None]:
    """(identity, fields, body) of the input; what the Writer no longer takes is refused by name."""
    if not isinstance(raw, dict):
        raise Refused(None, [Problem("/", "the input is a JSON object: {\"identity\"?, \"fields\": {...}, \"body\"?}",
                                     "invalid_payload")])
    problems: list[Problem] = []
    if "target" in raw:
        problems.append(Problem("/target", "the Core knows where a kind lies: name the artifact by 'identity' "
                                           "(a task's or slice's id) or leave it out", "invalid_payload"))
    if "request_id" in raw:
        problems.append(Problem("/request_id", "there is no request id: the same write sent again is a no-op",
                                "invalid_payload"))
    fields = raw.get("fields")
    if fields is None:
        fields = {k: v for k, v in raw.items() if k not in ("identity", "body", "target", "request_id")}
    if not isinstance(fields, dict):
        problems.append(Problem("/fields", "'fields' is a JSON object of the kind's fields", "invalid_payload"))
        fields = {}
    body = raw.get("body")
    if body is not None and not isinstance(body, str):
        problems.append(Problem("/body", "'body' is a string of prose", "invalid_payload"))
        body = None
    if problems:
        raise Refused(None, problems)
    identity = raw.get("identity")
    return (str(identity) if identity not in (None, "") else None), dict(fields), body


def _identity(spec: model.Kind, change_dir: Path, root: Path, identity: str | None) -> str | None:
    """The id of the artifact written: none for a one-file kind, the Worker's for a slice, the Worker's or
    the next number for a task, the next number for a new Decision."""
    ids = spec.ids
    if ids.how == "single":
        named = (spec.name, spec.place, Path(spec.place).stem, change_dir.name)  # change: its own id is fine
        if identity and identity not in named and not change_dir.name.startswith(identity + "-"):
            raise Refused(spec.name, [Problem("/identity", f"a {spec.name} is one file ({spec.place}): leave "
                                                           "'identity' out", "invalid_payload")])
        return None
    if ids.how in ("capability", "section"):
        # A slice is the group of the claims routed to one primary capability, named by it; spec-delta.md
        # holds one section per slice (3.4 П10).
        found = model.reference_problems(spec.name, change_dir, root, identity, {}) if identity else [
            Problem("/identity", f"a {spec.name} {'section ' if ids.how == 'section' else ''}is named by its "
                                 "slice's capability: send 'identity'")]
        found = [p for p in found if p.path == "/identity"]
        if found:
            raise Refused(spec.name, found, model.form(spec.name, change_dir, root, errors=found))
        return identity
    if identity and identity.lower() != "new":
        if ids.pattern and not re.match(ids.pattern, identity):
            example = (ids.template or "").format(n=1) or ids.prefix + "01"
            raise Refused(spec.name, [Problem("/identity", f"'{identity}' is not a {spec.name} id (like {example})",
                                              "invalid_payload")])
        return identity
    if ids.template is None:
        raise Refused(spec.name, [Problem("/identity", f"a {spec.name} is named by its id: send 'identity'",
                                          "invalid_payload")])
    folder = model.path_of(spec.name, change_dir, root, "x").parent
    taken = [int(m.group(1)) for m in (re.match(re.escape(ids.prefix) + r"([0-9]+)", p.name)
                                       for p in (folder.glob(f"{ids.prefix}*") if folder.is_dir() else [])) if m]
    return ids.template.format(n=max(taken + [0]) + 1)


def _read(path: Path) -> tuple[dict[str, Any] | None, str]:
    """(frontmatter or mapping, body) of a file as it is, or (None, '') when it cannot be read as its kind."""
    from deltafuse.core.artifact_reader import strict_read_artifact

    try:
        parsed = strict_read_artifact(path.read_bytes(), has_frontmatter_delimiters=not path.name.endswith(".yaml"))
    except Exception:  # noqa: BLE001 - unreadable: written by hand, replaced by a whole write
        return None, ""
    meta = parsed.metadata if isinstance(parsed.metadata, dict) else None
    return meta, (parsed.raw_body or "").replace("\r\n", "\n")  # a CRLF checkout (autocrlf) reads as LF


def last_vouched(rows: list[dict[str, Any]], rel: str) -> str | None:
    """The digest the last record naming `rel` gives it."""
    for row in reversed(rows):
        digest = (row.get("paths") or {}).get(rel)
        if isinstance(digest, str) and receipts.intact(row):
            return digest
    return None


_HEADING = re.compile(r"^# [^\n]*\n*")


def _title_of(body: str) -> str | None:
    first = body.lstrip("\n").split("\n", 1)[0]
    m = re.match(r"^# (?:[A-Z]+-[0-9]+: )?(.+)$", first)
    return m.group(1).strip() if m else None


def _core_fields(spec: model.Kind, ident: str | None, change_id: str, old: dict[str, Any] | None,
                 root: Path, change_dir: Path) -> dict[str, Any]:
    """What the Core writes into the kind's file: its id, its Change, what it keeps from before."""
    out: dict[str, Any] = {}
    for f in spec.fields:
        if f.owner != "core":
            continue
        if f.name == "id" and ident:
            out["id"] = ident
        elif f.name == "change":
            out["change"] = change_id
        elif spec.name == "slice" and f.name == "claims" and ident:
            out["claims"] = model.slice_claims(change_dir, ident)
        elif old is not None and f.name in old:
            out[f.name] = old[f.name]
    if spec.name == "decision":
        out.setdefault("status", "proposed")
    return out


def write(change_dir: Path | str, kind: str, raw: Any) -> dict[str, Any]:
    """One write: the file at the kind's place, then its `write` record. Raises Refused or WriterError."""
    from deltafuse.core.artifact_lock import ProductMutationLock, resolve_product_root
    from deltafuse.core.artifact_storage import atomic_create, atomic_replace
    from deltafuse.core.gates import fold

    change_path = named_change_dir(Path(change_dir))
    if not (change_path / "change.yaml").is_file():
        raise WriterError(f"{Path(change_dir).as_posix()} is not a Change directory (no change.yaml)",
                          "missing_change_authority")
    root = resolve_product_root(change_path)
    _check_pin(root)
    spec = KINDS.get(kind)
    if spec is None:
        raise Refused(None, [Problem("/kind", f"'{kind}' is not a kind the Worker writes; valid: "
                                              f"{', '.join(KINDS)}", "invalid_payload")])
    identity, fields, body = split_envelope(raw)
    with ProductMutationLock(root):
        state = fold(change_path)
        if state.chain_errors:
            raise WriterError(f"the journal of {state.change_id} is damaged: " + "; ".join(state.chain_errors[:2]),
                              "journal_damaged")
        if state.closed is not None or state.archived is not None:
            raise WriterError(f"{state.change_id} is closed: nothing more is written into it", "change_closed")
        ident = _identity(spec, change_path, root, identity)
        path = model.path_of(kind, change_path, root, ident)
        rel = receipts.rel_to(root, path)
        old, old_body = _read(path) if path.is_file() else (None, "")
        vouched = last_vouched(state.rows, rel)
        hand = path.is_file() and (
            (vouched is not None and vouched != receipts.file_digest(path))
            or (vouched is None and spec.place not in _SCAFFOLDED)
        )
        meta, text_body, problems = _merge(spec, ident, state.change_id, old, old_body, fields, body, hand, root, change_path)
        # The owner step first: once it is closed nothing else about the write matters.
        owner = model.owner_step_problems(kind, state.held, receipts.rel_to(root, change_path), old, meta,
                                          body_changed=spec.body and text_body.strip() != old_body.strip())
        problems = owner or problems or model.reference_problems(kind, change_path, root, ident, meta)
        if problems:
            raise Refused(kind, problems, model.form(kind, change_path, root, ident=ident, errors=problems))
        data = serialize(spec, meta, text_body).encode("utf-8")
        operation = "update" if path.is_file() else "create"
        if path.is_file() and path.read_bytes() == data and vouched == receipts.file_digest(path):
            return {"ok": True, "operation": "unchanged", "kind": kind, "id": ident or kind, "target": rel}
        if not (path.is_file() and path.read_bytes() == data):
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                atomic_replace(path, data)
            else:
                atomic_create(path, data)
        paths = {rel: receipts.file_digest(path)}
        record = receipts.append(
            change_path, change=state.change_id, kind="write", by="worker",
            act={"artifact": kind, "id": ident or kind, "operation": operation, "fields": sorted(fields)},
            paths=paths,
        )
    return {"ok": True, "operation": operation, "kind": kind, "id": ident or kind, "target": rel,
            "digest": record["digest"]}


def _check_pin(root: Path) -> None:
    from deltafuse.core.artifact_registry import ArtifactRegistry, ArtifactRegistryError
    from deltafuse.core.assets import AssetError

    try:
        ArtifactRegistry(root).verify_product_lock(root)
    except (ArtifactRegistryError, AssetError) as ex:
        raise WriterError(f"the product's pin does not hold: {ex}", "pin") from ex


def _merge(spec: model.Kind, ident: str | None, change_id: str, old: dict[str, Any] | None, old_body: str,
           fields: dict[str, Any], body: str | None, hand: bool, root: Path, change_dir: Path
           ) -> tuple[dict[str, Any], str, list[Problem]]:
    """The kind's new content: the fields sent over what is there; the body sent, or the one there."""
    problems: list[Problem] = []
    worker = {f.name: f for f in spec.worker_fields}
    core = {f.name for f in spec.fields if f.owner == "core"}
    sent: dict[str, Any] = {}
    for name, value in fields.items():
        if name in worker:
            sent[name] = value
        elif name in core:
            if old is None or old.get(name) != value:
                problems.append(Problem(f"/{name}", _CORE_FIELD.get(name, f"{name} is the Core's: leave it out"),
                                        "invalid_payload"))
        elif name in _CORE_FIELD:
            problems.append(Problem(f"/{name}", _CORE_FIELD[name], "invalid_payload"))
        else:
            problems.append(Problem(f"/{name}", f"'{name}' is not a field of a {spec.name}; its fields: "
                                                f"{', '.join(worker)}", "invalid_payload"))
    for f in spec.worker_fields:
        # A field the Worker sends in another shape than it is stored (request claims: a list in, the Core
        # numbers them CR-001, CR-002, ... in that order).
        if f.input is not None and f.name in sent and not isinstance(sent[f.name], dict):
            found = model.input_problems(f, sent[f.name])
            problems += found
            if not found:
                sent[f.name] = model.numbered(sent[f.name])
    if hand:
        missing = [n for n, f in worker.items() if f.required and n not in sent]
        if missing:
            problems.append(Problem("/", f"{spec.place.replace('{id}', ident or '')} was edited by hand since its "
                                         "last write: its bytes carry no Core record. Send every field of the kind "
                                         f"(missing: {', '.join(missing)}) and the Writer writes it whole",
                                    "invalid_payload"))
    base = {} if (old is None or hand) else {k: v for k, v in old.items() if k in worker}
    meta = {**_core_fields(spec, ident, change_id, old, root, change_dir), **base, **sent}
    text_body = old_body if body is None else body
    if spec.ids.how == "section":
        # spec-delta.md: the write replaces its slice's section `## <capability>`, the others stay.
        if body is None or not body.strip():
            problems.append(Problem("/body", f"the prose of {ident}'s specification change: what the requirements "
                                             "it changes now say and why", "invalid_payload"))
        # A file edited by hand keeps none of its sections: the write is whole (owner's decision 7).
        text_body = replace_section("" if hand else old_body, ident or "", body or "")
    for f in spec.fields:
        if f.stored != "heading":
            continue
        sent_title = meta.pop(f.name, None)
        if sent_title is not None and (not isinstance(sent_title, str) or not sent_title.strip()):
            problems.append(Problem(f"/{f.name}", f"{f.instruction}; got {sent_title!r}", "invalid_payload"))
            sent_title = None
        body_title = _title_of(text_body)
        rest = _HEADING.sub("", text_body.lstrip("\n"), count=1) if body_title else text_body
        title = (sent_title or "").strip() or body_title or (None if hand else _title_of(old_body))
        if not title:
            problems.append(Problem(f"/{f.name}", f"missing: {f.instruction}", "invalid_payload"))
        else:
            text_body = f"# {ident}: {title}\n\n{rest.lstrip()}"
    problems += model.schema_problems(spec.name, meta)
    return meta, text_body, problems


_SECTION = re.compile(r"^## (\S+)[ \t]*$", re.MULTILINE)


def sections_of(body: str) -> list[tuple[str, str]]:
    """(name, text) of each `## <name>` section of a body, in order; text before the first is dropped."""
    found = list(_SECTION.finditer(body))
    return [(m.group(1), body[m.end():found[i + 1].start() if i + 1 < len(found) else len(body)].strip("\n"))
            for i, m in enumerate(found)]


def replace_section(old_body: str, name: str, text: str) -> str:
    """The body with section `## <name>` holding `text` (a heading of its own in `text` is dropped)."""
    text = re.sub(rf"^\s*## {re.escape(name)}[ \t]*\n", "", text.replace("\r\n", "\n")).strip("\n")
    rows = dict(sections_of(old_body))
    rows[name] = text
    return "\n\n".join(f"## {key}\n\n{value}".rstrip() for key, value in rows.items()) + "\n"


def serialize(spec: model.Kind, meta: dict[str, Any], body: str) -> str:
    from deltafuse.core.artifact_codec import strict_encode_yaml

    text = strict_encode_yaml(meta, kind=spec.name)
    if not spec.body and not spec.place.endswith(".md"):
        return text
    body = body.strip("\n")
    return f"---\n{text}---\n\n{body}\n" if body else f"---\n{text}---\n"


def write_artifact(change_dir: Path | str, kind: str, *, fields: dict[str, Any] | None = None,
                   identity: str | None = None, body: str | None = None) -> dict[str, Any]:
    """`write` with the envelope's parts as arguments."""
    raw: dict[str, Any] = {"fields": dict(fields or {})}
    if identity is not None:
        raw["identity"] = identity
    if body is not None:
        raw["body"] = body
    return write(change_dir, kind, raw)
