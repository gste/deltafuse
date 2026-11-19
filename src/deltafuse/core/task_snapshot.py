"""The product files of a Change's tasks as the `declaring` gate found them.

ref-m04-363-2 (2026-10-11): in Implement the reference wrote TASK-002 to the accepted spec, proved
four of its own frozen tests contradictory and blocked the task, leaving its code in
`src/ratelimit/limiter.py`. The human reopened it; the Core archived the Red but left the code,
so the corrected oracle passed on it - Red `already-green` for a task promising a delta - and the
run ended. A reopened task is declared again against the product as it was before Implement.

The `declaring` gate - every Red taken, no product code written for the tasks yet - records the
manifest of the code and the specification in its record (`tree`, core/manifest.py) and copies
each task's product files (its `allowed_paths` outside Declare's test globs, stubs included) into
the Change: `<change>/snapshots/<sha256>`, named by line-ending-normalised content, so the copies
go to the archive with the Change and a deep source path does not make a long one (Fuse-Back,
Gradle J01, 2026-10-21: "Filename too long"). The record names the paths it covered
(`act.copied`). Reopening a task restores each of its files to what the first `declaring` gate that
covered the path recorded (FL-9: the gate is passed again after a rewind, with the tasks' code
already written; a path a task gained later is taken by the gate that first saw it). A path the manifest does not cover - outside the code roots,
the ops roots and the specification - is not restored (3.4 П2 adds the Change's write set to the
code section). A sibling that changed the same file loses that change too; its evidence goes stale
and the queue sends it back to Implement (owner decision 2026-10-11: honest, though it costs).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from deltafuse.core import manifest, receipts
from deltafuse.core.context import matches_contract_globs, phase_write_globs, posix_relpath

ABSENT = "absent"


def snapshot_copy(change_path: Path, digest: str) -> Path:
    """Where the copy of the content with this digest is kept: in the Change."""
    return Path(change_path) / receipts.SNAPSHOTS / digest


def task_product_paths(meta: dict[str, Any]) -> list[str]:
    """A task's product files: listed `allowed_paths` (no globs) outside Declare's test globs."""
    tests = [g for g in phase_write_globs("declare", "code") if not g.startswith("docs/")]
    out: list[str] = []
    for raw in meta.get("allowed_paths") or []:
        if not isinstance(raw, str) or any(ch in raw for ch in "*?["):
            continue
        rel = posix_relpath(raw)
        if rel and not matches_contract_globs(rel, tests):
            out.append(rel)
    return out


def _tasks(change_path: Path) -> list[dict[str, Any]]:
    from deltafuse.core.frontmatter import parse_frontmatter
    from deltafuse.core.gates import closed_tasks

    closed = closed_tasks(change_path)
    out: list[dict[str, Any]] = []
    for tf in sorted((change_path / "tasks").glob("*.md")):
        try:
            meta, _ = parse_frontmatter(tf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - an unreadable task is reported by the gate itself
            continue
        if isinstance(meta, dict) and meta.get("id") not in closed:
            out.append(meta)
    return out


def declaring_paths(change_path: Path) -> list[str]:
    """The product files of the Change's live tasks: what a `declaring` gate covers (`act.copied`)."""
    return sorted({rel for meta in _tasks(Path(change_path)) for rel in task_product_paths(meta)})


def record_declaring_snapshot(product_root: Path, change_path: Path) -> dict[str, str]:
    """Copy every live task's existing product files into the Change; return the copies written
    ({product-relative path of the copy: its digest}) - the bytes the gate's record vouches for."""
    from deltafuse.core.artifact_storage import atomic_create

    root = Path(product_root)
    written: dict[str, str] = {}
    for meta in _tasks(Path(change_path)):
        for rel in task_product_paths(meta):
            source = root / rel
            if not source.is_file():
                continue
            data = source.read_bytes()
            digest = receipts.content_digest(data)
            copy = snapshot_copy(change_path, digest)
            if not copy.is_file():
                copy.parent.mkdir(parents=True, exist_ok=True)
                atomic_create(copy, data)
            written[receipts.rel_to(root, copy)] = digest
    return dict(sorted(written.items()))


def _declaring_records(change_path: Path) -> list[dict[str, Any]]:
    return [
        row for row in receipts.records(change_path)
        if row.get("kind") in ("gate", "transition") and (row.get("act") or {}).get("gate") in ("declaring", "declared")
        and isinstance(row.get("tree"), dict)
    ]


def declaring_snapshot(change_path: Path, meta: dict[str, Any] | None = None) -> dict[str, str] | None:
    """{path: digest or `absent`} of the product files of the Change's live tasks (or of one task,
    ``meta``) as its first `declaring` gate found them; None before that gate."""
    change_path = Path(change_path)
    gates = _declaring_records(change_path)
    if not gates:
        return None
    from deltafuse.core.fsm import find_repo_root

    root = find_repo_root(change_path)
    loaded: dict[str, dict[str, str] | None] = {}
    out: dict[str, str] = {}
    for task in [meta] if meta is not None else _tasks(change_path):
        for rel in task_product_paths(task):
            section = manifest.section_of(root, rel)
            # The first gate that covered the path (FL-9); a path no gate covered yet: the latest.
            gate = next((g for g in gates if rel in ((g.get("act") or {}).get("copied") or [])), gates[-1])
            digest = gate["tree"].get(section) if section else None
            if not digest:
                continue
            if digest not in loaded:
                loaded[digest] = manifest.load(change_path, digest)
            entries = loaded[digest]
            if entries is not None:
                out[rel] = entries.get(rel, ABSENT)
    return dict(sorted(out.items()))


def restore_plan(
    product_root: Path, change_path: Path, meta: dict[str, Any]
) -> tuple[list[tuple[str, bytes | None]], list[str]]:
    """What restoring a task's files would write: [(path, bytes or None to delete)], and why not.

    A copy whose content no longer matches its name, or a manifest of the gate that does not
    rebuild, is refused: the gate's record is what it saw.
    """
    change_path = Path(change_path)
    gates = _declaring_records(change_path)
    if not gates:
        return [], []
    problems: list[str] = []
    for gate in gates:
        for section in ("code", "spec"):
            digest = gate["tree"].get(section)
            if digest and manifest.load(change_path, digest) is None:
                problems.append(f"the {section} manifest a declaring gate recorded ({digest[:12]}) is missing or altered")
    if problems:
        return [], sorted(set(problems))
    plan: list[tuple[str, bytes | None]] = []
    for rel, digest in (declaring_snapshot(change_path, meta) or {}).items():
        if digest == ABSENT:
            plan.append((rel, None))
            continue
        copy = snapshot_copy(change_path, digest)
        data = copy.read_bytes() if copy.is_file() else None
        if data is None or receipts.content_digest(data) != digest:
            problems.append(f"the copy of {rel} taken at the declaring gate is missing or altered ({copy})")
            continue
        plan.append((rel, data))
    return plan, problems


def apply_restore(product_root: Path, plan: list[tuple[str, bytes | None]]) -> list[str]:
    """Write the plan; return the paths whose content changed."""
    changed: list[str] = []
    for rel, data in plan:
        target = Path(product_root) / rel
        if data is None:
            if target.exists():
                target.unlink()
                changed.append(rel)
            continue
        if not target.is_file() or target.read_bytes() != data:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            changed.append(rel)
    return changed
