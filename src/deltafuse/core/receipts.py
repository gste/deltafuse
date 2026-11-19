"""One record of what the Core did, kept with the Change it is about (3.4, П1; B-1, B-12).

Until 3.3 the Core appended every transition to `.deltafuse/transitions.jsonl`, every Human Gate
verdict to `.deltafuse/gate-journal.jsonl` (with `journal-head`), and left a file per Artifact
Writer write in `.deltafuse/receipts/`. Two branches that each ran a Change appended to the same
files, so merging them always conflicted, and any resolution broke the chain (B-1). The records
also never went to the archive with their Change (B-12).

Now there is one record format for every act of the Core:

* a Change's own journal, `docs/changes/<dir>/receipts.jsonl`: one line per act (`advance`,
  `state`, the Artifact Writer, `decide`, `archive`, `capability propose`), numbered by `seq` and
  linked by `prev`, the digest of the record before it. It lives in the Change directory and goes
  to the archive with it; a Change lives on one branch, so its journal has one writer.
* a product-level file per record, `.deltafuse/receipts/<ts>-<digest12>.json`, for what no Change
  owns: the human's allowance (П2), `init`, and a verdict on a Decision without a Change. They are
  only ever added; their set has no order.

A record's `digest` is the sha256 of its canonical JSON without `digest` (sorted keys, no spaces,
UTF-8), so a checkout that rewrites line endings does not move it, and `prev` is part of it. The
chain proves the shape and catches accidents - a line lost or reordered in a bad merge, a hand
edit, a record of another Change - not the author: anyone can recompute an unkeyed digest
(docs/contracts/leash.md). The Worker errs; it does not attack.

`paths` names every file the act wrote, moved or removed, with the sha256 of its line-ending
normalised content or `deleted`; that is what vouches for bytes the Worker did not write. `tree`
holds the digests of the manifest sections at that moment (core/manifest.py).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from deltafuse.core.product_layout import normalize_line_endings, posix_relpath

VERSION = 1
JOURNAL = "receipts.jsonl"
MANIFESTS = "manifests"
SNAPSHOTS = "snapshots"
PRODUCT_DIR = ".deltafuse/receipts"
DELETED = "deleted"
CHANGE_HOMES = ("docs/changes", "docs/archive/changes")
# What a Change journal holds, and what a product-level file may be.
CHANGE_KINDS = frozenset({"transition", "state", "write", "decide", "archive", "capability"})
PRODUCT_KINDS = frozenset({"allow", "init", "decide"})
KINDS = CHANGE_KINDS | PRODUCT_KINDS
BY = frozenset({"worker", "human"})
HUMAN_CHECKS = frozenset({"none", "password"})
# The shared 3.3 journals: nothing in 3.4 reads them; `init --force` moves them to the archive.
LEGACY_JOURNALS = (".deltafuse/transitions.jsonl", ".deltafuse/gate-journal.jsonl", ".deltafuse/journal-head")
LEGACY_HOME = "docs/archive/legacy-3.3"
# A capability record vouches for its own catalog entry, keyed `<catalog>#<domain>.<name>`.
CATALOG_REL = "docs/spec/_capabilities.yaml"

# The verdicts that close a Decision or a spec delta.
TERMINAL_STATUSES = frozenset({"accepted", "rejected"})

_PRODUCT_NAME = re.compile(r"^(?P<ts>\d{8}T\d{6}Z)-(?P<digest>[0-9a-f]{12})\.json$")


class ReceiptError(Exception):
    """A record could not be written, or the journal it would extend is damaged."""


# --- digests ------------------------------------------------------------------------------------


def canonical(value: Any) -> bytes:
    """The one serialisation every digest is taken over."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def record_digest(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical({k: v for k, v in record.items() if k != "digest"})).hexdigest()


def intact(record: Any) -> bool:
    return isinstance(record, dict) and record.get("digest") == record_digest(record)


def content_digest(data: bytes) -> str:
    """sha256 of a file's content, the same for its CRLF and LF checkouts (binary as it is)."""
    return hashlib.sha256(normalize_line_endings(data)).hexdigest()


def file_digest(path: Path | str) -> str:
    path = Path(path)
    return content_digest(path.read_bytes()) if path.is_file() else DELETED


def entry_digest(entry: Any) -> str:
    """The digest a capability record gives its catalog entry."""
    return hashlib.sha256(canonical(entry)).hexdigest()


def catalog_key(name: str) -> str:
    return f"{CATALOG_REL}#{name}"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rel_to(product_root: Path | str, path: Path | str) -> str:
    return Path(path).resolve().relative_to(Path(product_root).resolve()).as_posix()


def digests_of(product_root: Path | str, files: Iterable[Path | str]) -> dict[str, str]:
    """{product-relative path: digest or `deleted`} for each file."""
    root = Path(product_root)
    out: dict[str, str] = {}
    for item in files:
        path = Path(item)
        if not path.is_absolute():
            path = root / path
        out[rel_to(root, path)] = file_digest(path)
    return out


# --- a Change's journal ------------------------------------------------------------------------


def journal_path(change_dir: Path | str) -> Path:
    return Path(change_dir) / JOURNAL


def parse_journal(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The records of a journal's text, and a problem per line that is not one."""
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {number} is not JSON")
            continue
        if not isinstance(row, dict):
            problems.append(f"line {number} is not a record")
            continue
        rows.append(row)
    return rows, problems


def records(change_dir: Path | str) -> list[dict[str, Any]]:
    """Every record of the Change's journal, oldest first; nothing when it has none."""
    path = journal_path(change_dir)
    if not path.is_file():
        return []
    return parse_journal(path.read_text(encoding="utf-8"))[0]


def chain_errors_of(
    rows: list[dict[str, Any]], *, change_id: str | None = None, problems: Iterable[str] = ()
) -> list[str]:
    """Why these records are not one Change's intact journal: `seq` from 1 without a gap, each
    `prev` the digest of the record before, each `digest` its own, each of this Change."""
    errors = [f"receipts.jsonl: {problem}" for problem in problems]
    prev = ""
    for index, row in enumerate(rows, start=1):
        seq = row.get("seq")
        label = f"receipts.jsonl record {index} (seq {seq})"
        if row.get("v") != VERSION:
            errors.append(f"{label} is not a version {VERSION} record")
        if seq != index:
            errors.append(f"{label}: expected seq {index} - a record is missing, repeated or out of order")
        elif row.get("prev") != prev:
            errors.append(f"{label}: prev does not name the record before it - a record is missing or out of order")
        if not intact(row):
            errors.append(f"{label}: its digest does not match it - the record was edited")
        if row.get("kind") not in CHANGE_KINDS:
            errors.append(f"{label}: kind {row.get('kind')!r} is not one a Change journal holds")
        if change_id is not None and row.get("change") != change_id:
            errors.append(f"{label} belongs to Change {row.get('change')!r}, not {change_id}")
        prev = row.get("digest") if isinstance(row.get("digest"), str) else ""
    return errors


def chain_errors(change_dir: Path | str, change_id: str | None = None) -> list[str]:
    path = journal_path(change_dir)
    if not path.is_file():
        return []
    rows, problems = parse_journal(path.read_text(encoding="utf-8"))
    return chain_errors_of(rows, change_id=change_id, problems=problems)


def _base_record(kind: str, *, change: str | None, act: dict[str, Any], paths: dict[str, str] | None,
                 by: str, human_check: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise ReceiptError(f"unknown record kind {kind!r}")
    if by not in BY:
        raise ReceiptError(f"unknown actor {by!r}")
    if human_check not in HUMAN_CHECKS:
        raise ReceiptError(f"unknown human_check {human_check!r}")
    clean = {posix_relpath(str(k)): str(v) for k, v in (paths or {}).items()}
    return {
        "v": VERSION,
        "change": change,
        "kind": kind,
        "by": by,
        "human_check": human_check,
        "ts": utc_now(),
        "act": dict(act),
        "paths": dict(sorted(clean.items())),
    }


def append(
    change_dir: Path | str,
    *,
    change: str,
    kind: str,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    tree: dict[str, str] | None = None,
    by: str = "worker",
    human_check: str = "none",
) -> dict[str, Any]:
    """Append one record to the Change's journal; the caller holds the product mutation lock.

    A damaged journal is refused: a record appended after a lost one would carry the loss on.
    """
    if kind not in CHANGE_KINDS:
        raise ReceiptError(f"a Change journal does not hold {kind!r} records")
    path = journal_path(change_dir)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    rows, problems = parse_journal(text)
    broken = chain_errors_of(rows, change_id=change, problems=problems)
    if broken:
        raise ReceiptError(f"the journal of {change} is damaged, nothing was recorded: " + "; ".join(broken[:3]))
    record = _base_record(kind, change=change, act=act, paths=paths, by=by, human_check=human_check)
    record = {"v": VERSION, "seq": len(rows) + 1, "prev": rows[-1]["digest"] if rows else "", **record}
    if tree is not None:
        record["tree"] = dict(sorted(tree.items()))
    record["digest"] = record_digest(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        if text and not text.endswith("\n"):
            handle.write("\n")
        handle.write(canonical(record).decode("utf-8") + "\n")
    return record


def latest(rows: list[dict[str, Any]], kind: str | None = None) -> dict[str, Any] | None:
    for row in reversed(rows):
        if kind is None or row.get("kind") == kind:
            return row
    return None


def latest_tree(rows: list[dict[str, Any]]) -> dict[str, str]:
    """The `tree` of the newest record that has one."""
    for row in reversed(rows):
        if isinstance(row.get("tree"), dict):
            return dict(row["tree"])
    return {}


# --- product-level records ---------------------------------------------------------------------


def product_dir(product_root: Path | str) -> Path:
    return Path(product_root) / PRODUCT_DIR


def product_name_ok(name: str) -> bool:
    return _PRODUCT_NAME.match(name) is not None


def write_product_record(
    product_root: Path | str,
    *,
    kind: str,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    by: str = "human",
    human_check: str = "none",
    change: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Write one product-level record as its own file; never replaces one."""
    from deltafuse.core.artifact_storage import atomic_create

    if kind not in PRODUCT_KINDS:
        raise ReceiptError(f"a product-level record is not {kind!r}")
    record = _base_record(kind, change=change, act=act, paths=paths, by=by, human_check=human_check)
    record["digest"] = record_digest(record)
    stamp = record["ts"].replace("-", "").replace(":", "")
    target = product_dir(product_root) / f"{stamp}-{record['digest'][:12]}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        atomic_create(target, canonical(record) + b"\n")
    return target, record


def product_record_errors(name: str, data: bytes | None) -> list[str]:
    """Why a file in `.deltafuse/receipts/` is not a product-level record the Core wrote."""
    match = _PRODUCT_NAME.match(name)
    if match is None:
        return [f"'{name}' is not named <ts>-<digest12>.json"]
    try:
        record = json.loads((data or b"").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ["not a JSON record"]
    if not isinstance(record, dict) or record.get("v") != VERSION:
        return [f"not a version {VERSION} record"]
    errors = []
    if record.get("kind") not in PRODUCT_KINDS:
        errors.append(f"kind {record.get('kind')!r} is not a product-level record")
    if not intact(record):
        errors.append("its digest does not match it - the record was edited")
    elif record["digest"][:12] != match["digest"]:
        errors.append("its name does not carry its digest")
    return errors


def product_records(product_root: Path | str) -> list[dict[str, Any]]:
    """The intact product-level records, by time."""
    folder = product_dir(product_root)
    out: list[tuple[str, str, dict[str, Any]]] = []
    if not folder.is_dir():
        return []
    for path in folder.glob("*.json"):
        data = path.read_bytes()
        if product_record_errors(path.name, data):
            continue
        record = json.loads(data.decode("utf-8"))
        out.append((str(record.get("ts")), path.name, record))
    return [record for _, _, record in sorted(out, key=lambda item: (item[0], item[1]))]


# --- readers -----------------------------------------------------------------------------------


def change_dirs(product_root: Path | str, *, archived: bool = True) -> dict[str, Path]:
    """Change id -> directory, live Changes first (a live one wins over an archived one)."""
    import yaml

    root = Path(product_root)
    out: dict[str, Path] = {}
    homes = CHANGE_HOMES if archived else CHANGE_HOMES[:1]
    for home in homes:
        for change_yaml in sorted((root / home).glob("*/change.yaml")):
            try:
                data = yaml.safe_load(change_yaml.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001 - an unreadable package names no id
                data = {}
            change_id = data.get("id") if isinstance(data, dict) else None
            out.setdefault(str(change_id or change_yaml.parent.name), change_yaml.parent)
    return out


def find_change_dir(product_root: Path | str, change_id: str | None) -> Path | None:
    if not change_id:
        return None
    return change_dirs(product_root).get(str(change_id))


def latest_decide(rows: list[dict[str, Any]], rel: str) -> dict[str, Any] | None:
    """The newest intact `decide` record that wrote this path: the human's last word on it."""
    want = posix_relpath(rel)
    for row in reversed(rows):
        if row.get("kind") == "decide" and intact(row) and want in (row.get("paths") or {}):
            return row
    return None


def verdict_stands(
    rows: list[dict[str, Any]],
    *,
    rel: str,
    verdict: str,
    status: str,
    artifact: Path | None = None,
    artifact_id: str | None = None,
) -> bool:
    """The human's latest verdict on this file is this one, and the file is still what it wrote."""
    record = latest_decide(rows, rel)
    if record is None:
        return False
    act = record.get("act") or {}
    if act.get("verdict") != verdict or act.get("status") != status:
        return False
    if artifact_id and act.get("id") != artifact_id:
        return False
    if artifact is not None and Path(artifact).is_file():
        return record["paths"].get(posix_relpath(rel)) == file_digest(artifact)
    return True


def decision_rows(product_root: Path | str, change_id: str | None) -> list[dict[str, Any]]:
    """Where a verdict on a Decision is recorded: the journal of its Change (live or archived),
    then the product-level records, newest last."""
    found = find_change_dir(product_root, change_id)
    rows = [row for row in records(found) if row.get("kind") == "decide"] if found is not None else []
    rows += [row for row in product_records(product_root) if row.get("kind") == "decide"]
    return sorted(rows, key=lambda row: str(row.get("ts") or ""))


def task_verdict(change_dir: Path | str, task: str) -> str | None:
    """The human's latest verdict on this task of the Change (`cancelled`, `reopened`), or None."""
    for row in reversed(records(change_dir)):
        act = row.get("act") or {}
        if row.get("kind") == "decide" and act.get("verdict") == "task" and act.get("id") == task and intact(row):
            status = act.get("status")
            return status if isinstance(status, str) else None
    return None


def vouched(product_root: Path | str, *, head: str | None = None) -> dict[str, set[str]]:
    """Path -> every digest (or `deleted`) a record of the Core vouches for: the union of the
    `paths` of every Change journal, live and archived, and of the product-level records, as they
    are at ``head`` (a revision, the index, or the working tree when None)."""
    from deltafuse.core import leash

    root = Path(product_root)
    out: dict[str, set[str]] = {}

    def take(row: Any) -> None:
        if not intact(row):
            return
        for rel, digest in (row.get("paths") or {}).items():
            if isinstance(rel, str) and isinstance(digest, str) and digest:
                out.setdefault(posix_relpath(rel), set()).add(digest.removeprefix("sha256:").lower())

    if head == leash.INDEX:
        for rel, digests in vouched(root, head=None).items():
            out.setdefault(rel, set()).update(digests)
    _legacy_vouched(root, head, out)
    for rel in record_files(root, head=head):
        data = leash._bytes_at(root, rel, head=head)
        if data is None:
            continue
        if rel.endswith("/" + JOURNAL):
            for row in parse_journal(data.decode("utf-8", errors="replace"))[0]:
                take(row)
        else:
            try:
                take(json.loads(data.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
    return out


def _legacy_vouched(root: Path, head: str | None, out: dict[str, set[str]]) -> None:
    """The 3.3 writers' digests: Writer receipt files, `sha256` of transitions.jsonl and
    `artifact_sha256` of the gate journal. Read while those writers still write them."""
    from deltafuse.core import leash

    def add(rel: Any, digest: Any) -> None:
        if isinstance(rel, str) and isinstance(digest, str) and digest:
            out.setdefault(posix_relpath(rel), set()).add(digest.removeprefix("sha256:").lower())

    if head is None:
        folder = product_dir(root)
        names = [f"{PRODUCT_DIR}/{p.name}" for p in folder.glob("*.json")] if folder.is_dir() else []
    else:
        listing = ("ls-files",) if head == leash.INDEX else ("ls-tree", "-r", "--name-only", head)
        names = [line for line in leash._git(root, *listing, PRODUCT_DIR).stdout.splitlines() if line.endswith(".json")]
    for rel in names:
        if product_name_ok(rel.rsplit("/", 1)[-1]):
            continue
        try:
            receipt = json.loads(leash._bytes_at(root, rel, head=head) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(receipt, dict) and receipt.get("outcome", "committed") == "committed":
            add(receipt.get("target"), receipt.get("result_sha256"))
    for journal, key in ((".deltafuse/transitions.jsonl", "sha256"), (".deltafuse/gate-journal.jsonl", "artifact_sha256")):
        text = leash._bytes_at(root, journal, head=head) or b""
        for row in parse_journal(text.decode("utf-8", errors="replace"))[0]:
            add(row.get("path"), row.get(key))


def record_files(product_root: Path | str, *, head: str | None = None) -> list[str]:
    """Every Change journal and product-level record at ``head``, product-relative."""
    from deltafuse.core import leash

    root = Path(product_root)
    if head is None:
        names = [p.relative_to(root).as_posix() for home in CHANGE_HOMES for p in (root / home).glob(f"*/{JOURNAL}")]
        names += [p.relative_to(root).as_posix() for p in product_dir(root).glob("*.json")]
    else:
        listing = ("ls-files", "--") if head == leash.INDEX else ("ls-tree", "-r", "--name-only", head, "--")
        try:
            names = leash._git_names(root, *listing, *CHANGE_HOMES, PRODUCT_DIR, what="list the Core's records")
        except leash.LeashError:
            names = []
    out = []
    for name in names:
        rel = posix_relpath(name)
        if is_journal(rel) or (rel.startswith(PRODUCT_DIR + "/") and product_name_ok(rel.rsplit("/", 1)[-1])):
            out.append(rel)
    return sorted(set(out))


def is_journal(rel: str) -> bool:
    parts = posix_relpath(rel).split("/")
    return parts[-1] == JOURNAL and (
        (len(parts) == 4 and parts[:2] == ["docs", "changes"])
        or (len(parts) == 5 and parts[:3] == ["docs", "archive", "changes"])
    )


def record_path_kind(rel: str) -> str | None:
    """What kind of Core record a path is: `journal`, `manifest`, `snapshot`, `product`, or None."""
    rel = posix_relpath(rel)
    if is_journal(rel):
        return "journal"
    parts = rel.split("/")
    if parts[:2] == [".deltafuse", "receipts"] and len(parts) == 3 and product_name_ok(parts[2]):
        return "product"
    for depth in (3, 4):  # docs/changes/<dir>/..., docs/archive/changes/<dir>/...
        home = "/".join(parts[: depth - 1])
        if home in CHANGE_HOMES and len(parts) == depth + 2 and parts[depth] in (MANIFESTS, SNAPSHOTS):
            return "manifest" if parts[depth] == MANIFESTS else "snapshot"
    return None


def legacy_journals(product_root: Path | str) -> list[str]:
    """The 3.3 shared journals still in place: a 3.4 Core refuses the product until `init --force`."""
    root = Path(product_root)
    return [rel for rel in LEGACY_JOURNALS if (root / rel).is_file()]


def legacy_refusal(product_root: Path | str) -> str | None:
    found = legacy_journals(product_root)
    if not found:
        return None
    return (
        f"this product keeps the 3.3 journals ({', '.join(found)}), which DeltaFuse 3.4 does not read: "
        "upgrade it with `deltafuse init <product-root> --force`"
    )
