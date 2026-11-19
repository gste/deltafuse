"""Apply an explicit Human Gate choice (kernel, no LLM, no auto-accept)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from deltafuse.core.artifact_lock import ProductMutationLock
from deltafuse.core.artifact_storage import atomic_create, atomic_replace
from deltafuse.core.frontmatter import FrontmatterParseError, parse_frontmatter, replace_frontmatter

from deltafuse.core.fsm import can_transition, check_gate, find_repo_root, verification_gap
from deltafuse.core import gate_password, receipts
from deltafuse.core.receipts import ReceiptError
from deltafuse.core.integrity import list_proposed_decisions_for_change
from deltafuse.core.queue import load_product_root
from deltafuse.core.task_snapshot import apply_restore, restore_plan
from deltafuse.core.transitions import (
    CLOSE_STATUSES,
    CLOSE_VERDICT,
    GAP_REOPEN_FROM,
    GAP_REOPEN_TO,
    GATE_TARGETS,
    SPEC_REJECT_FROM,
    SPEC_REJECT_TO,
    SPEC_REJECTED_GAP,
    REWIND_GAP,
    REWIND_SPEC_REJECTED,
    REWIND_TASK_REOPEN,
    TASK_REOPEN_FROM,
    TASK_REOPEN_TO,
    TransitionError,
    _artifact_file,
    advance_change,
    open_gap_reopen,
    record_change_status,
    record_decide,
    set_artifact_status,
)

DECIDE_STATUSES = ("accepted", "rejected")


class DecideError(Exception):
    """Invalid Human Gate apply (missing artifact, bad id, mixed flags)."""


def _rel(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as ex:
        raise DecideError(f"Failed to parse '{path.as_posix()}': {ex}") from ex
    if not isinstance(data, dict):
        raise DecideError(f"'{path.as_posix()}' must be a YAML mapping")
    return data


def find_decision_file(product_root: Path, decision: str) -> Path:
    raw = decision.strip()
    if not raw:
        raise DecideError("Decision id is empty")
    candidate = Path(raw)
    if candidate.suffix == ".md" or "/" in raw or "\\" in raw:
        path = (product_root / raw).resolve() if not candidate.is_absolute() else candidate.resolve()
        try:
            path.relative_to(product_root.resolve())
        except ValueError as ex:
            raise DecideError(f"Decision path is outside the product: {raw}") from ex
        if not path.is_file():
            raise DecideError(f"Decision file not found: {raw}")
        return path
    dec_dir = product_root / "docs" / "decisions"
    if not dec_dir.is_dir():
        raise DecideError("docs/decisions/ is missing")
    matches = sorted(dec_dir.glob(f"{raw}*.md"))
    if not matches:
        raise DecideError(f"No decision file matches '{raw}'")
    if len(matches) > 1 and not any(p.stem == raw or p.name == f"{raw}.md" for p in matches):
        names = ", ".join(p.name for p in matches)
        raise DecideError(f"Decision id '{raw}' is ambiguous: {names}")
    exact = [p for p in matches if p.stem == raw or p.name.startswith(f"{raw}-") or p.stem.startswith(raw)]
    return exact[0] if exact else matches[0]


def _unblocks(product_root: Path, change_id: str, change_dir: Path) -> bool:
    """Whether answering a Decision returns its Change from `blocked-on-decision` to `analyzing`:
    no other proposed Decision is left bound to it."""
    change_file = change_dir / "change.yaml"
    if not change_file.is_file() or list_proposed_decisions_for_change(change_id, product_root):
        return False
    return _load_yaml_mapping(change_file).get("status") == "blocked-on-decision"


def _change_id_from_dir(change_dir: Path) -> str | None:
    change_file = change_dir / "change.yaml"
    if not change_file.is_file():
        return None
    try:
        data = _load_yaml_mapping(change_file)
    except DecideError:
        return None
    raw = data.get("id")
    return raw if isinstance(raw, str) and raw.strip() else None


def _optional_change_id(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    raise DecideError("change: must be a Change id or null")


def _check_password(product_root: Path, password_prompt: Callable[[], str] | None) -> str:
    """Ask for the Human Gate password when the product has one; before any write."""
    if not gate_password.is_enabled(product_root):
        return "none"
    if password_prompt is None:
        raise DecideError(
            "this product guards the Human Gate with a password; run `deltafuse decide` "
            "yourself in an interactive terminal"
        )
    try:
        password = password_prompt()
    except gate_password.GatePasswordError as ex:
        raise DecideError(str(ex)) from ex
    try:
        ok = gate_password.verify_password(product_root, password)
    except gate_password.GatePasswordError as ex:
        raise DecideError(str(ex)) from ex
    if not ok:
        raise DecideError("wrong Human Gate password; nothing was written")
    return "password"


def _record(change_dir: Path, **kwargs: Any) -> dict[str, Any]:
    """The one `decide` record of this act (transitions.record_decide)."""
    try:
        return record_decide(change_dir, **kwargs)
    except (ReceiptError, TransitionError, OSError) as ex:
        raise DecideError(f"the human's verdict was not recorded: {ex}") from ex


def _moved(product_root: Path, pairs: list[tuple[Path, Path]]) -> dict[str, str]:
    """`paths` of files `decide` moved: the source `deleted`, the copy by its content."""
    out: dict[str, str] = {}
    for source, target in pairs:
        out[_rel(product_root, source)] = receipts.DELETED
        out[_rel(product_root, target)] = receipts.file_digest(target)
    return out


def _require_change_dir(change_dir: Path, flag: str) -> None:
    if not (change_dir / "change.yaml").is_file():
        raise DecideError(f"{flag} requires a Change directory (path to change.yaml)")


def _check_note(note: str | None) -> None:
    if note is not None and len(note) > REOPEN_NOTE_MAX:
        raise DecideError(f"--note is longer than {REOPEN_NOTE_MAX} characters")


def _result(
    gate: str,
    status: str,
    human_check: str,
    ids: dict[str, Any],
    written: list[str],
    *,
    ok: bool = True,
    change_status: str | None = None,
    gate_errors: list[str] | None = None,
) -> dict[str, Any]:
    """What `decide` reports; `ids` (task, gap, decision, from) sit between human_check and written."""
    head = {"ok": ok, "gate": gate, "status": status, "human_check": human_check}
    return {**head, **ids, "written": written, "change_status": change_status, "gate_errors": gate_errors or []}


def cancel_task(
    change_dir: Path,
    task: str,
    *,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human cancels a task: what it promised is dropped from the Change.

    The Worker cannot (`deltafuse state` refuses `cancelled`); a task it cannot do it marks
    `blocked`, and this is one of the human's answers to that halt.
    """
    _require_change_dir(change_dir, "--task")
    product_root = find_repo_root(change_dir)
    human_check = _check_password(product_root, password_prompt)
    try:
        moved = set_artifact_status(change_dir, status="cancelled", task_id=task, human=True, record=False)
    except TransitionError as ex:
        raise DecideError(str(ex)) from ex
    task_file, task_id = _artifact_file(change_dir / "tasks", task, "task")
    rel = _rel(product_root, task_file)
    if not moved.get("unchanged"):
        with ProductMutationLock(product_root):
            _record(
                change_dir,
                act={"verdict": "task", "status": "cancelled", "id": task_id, "task_from": moved.get("from")},
                paths={moved["path"]: moved["digest"]},
                human_check=human_check,
            )
    return _result("task", "cancelled", human_check, {"task": task_id, "from": moved.get("from")}, [rel])


REOPEN_NOTE_MAX = 4000
EVIDENCE_PHASES = ("red", "green", "regression")


def reopened_dir(change_dir: Path) -> Path:
    """Where reopening archives a task's evidence: outside `evidence/`, which holds live records."""
    return change_dir / "reopened"


def _numbered_runs(root: Path, prefix: str) -> list[tuple[int, Path]]:
    if not root.is_dir():
        return []
    out = []
    for p in root.glob(f"{prefix}.*"):
        suffix = p.name[len(prefix) + 1 :]
        if p.is_dir() and suffix.isdigit():
            out.append((int(suffix), p))
    return out


def _latest_run(change_dir: Path, prefix: str) -> dict[str, Any] | None:
    """The newest `reopened/<prefix>.<n>/reopen.yaml`, with its `path` relative to the Change."""
    runs = _numbered_runs(reopened_dir(change_dir), prefix)
    if not runs:
        return None
    _, newest = max(runs)
    try:
        data = yaml.safe_load((newest / "reopen.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        data = None
    info = dict(data) if isinstance(data, dict) else {}
    info["path"] = newest.relative_to(change_dir).as_posix()
    return info


def _new_archive(change_dir: Path, prefix: str) -> Path:
    """`reopened/<prefix>.<n>/`, numbered one past the highest archive there."""
    root = reopened_dir(change_dir)
    number = max((n for n, _ in _numbered_runs(root, prefix)), default=0) + 1
    archive = root / f"{prefix}.{number}"
    archive.mkdir(parents=True, exist_ok=False)
    return archive


def _move_into(archive: Path, pairs: list[tuple[Path, str]], done: list[tuple[Path, Path]]) -> list[str]:
    """Move each existing source file into the archive under its name; return the names moved and
    add each (source, copy) to ``done``."""
    moved: list[str] = []
    for source, name in pairs:
        if source.is_file():
            source.replace(archive / name)
            moved.append(name)
            done.append((source, archive / name))
    return moved


def _write_reopen_info(archive: Path, info: dict[str, Any]) -> None:
    atomic_create(archive / "reopen.yaml", yaml.safe_dump(info, sort_keys=False, allow_unicode=True).encode("utf-8"))


def latest_reopen(change_dir: Path, task_id: str) -> dict[str, Any] | None:
    """The newest archive of a reopened task, with its `path` relative to the Change, or None."""
    return _latest_run(change_dir, task_id)


def reopen_task(
    change_dir: Path,
    task: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human reopens a blocked task: its declared oracle was wrong, Declare runs again.

    ref-m01-352 (2026-10-08): the Worker declared a Red test no code could pass, found it in
    Implement and marked the task blocked, as the skill says. Cancelling was the only answer,
    and it dropped the task's whole promise. Reopening archives the task's evidence under
    `reopened/<task>.<n>/` (the frozen oracle goes with its Red record), returns the task to
    `pending`, and records a `reopened` receipt; the Core then lets that task, and only it,
    be declared again while its Change is past Declare. `note` is what the human passes on.
    """
    _require_change_dir(change_dir, "--task")
    _check_note(note)
    product_root = find_repo_root(change_dir)
    task_file, task_id = _artifact_file(change_dir / "tasks", task, "task")
    meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or meta.get("status") != "blocked":
        raise DecideError(
            f"only a blocked task is reopened; {task_id} is "
            f"'{meta.get('status') if isinstance(meta, dict) else None}'"
        )
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    plan, problems = restore_plan(product_root, change_dir, meta)
    if problems:
        raise DecideError("cannot reopen: " + "; ".join(problems) + "; nothing was written")
    human_check = _check_password(product_root, password_prompt)
    try:
        moved = set_artifact_status(change_dir, status="pending", task_id=task_id, human=True, record=False)
    except TransitionError as ex:
        raise DecideError(str(ex)) from ex
    rel = _rel(product_root, task_file)
    with ProductMutationLock(product_root):
        archive = _new_archive(change_dir, task_id)
        pairs: list[tuple[Path, Path]] = []
        archived = _move_into(
            archive,
            [(change_dir / "evidence" / phase / f"{task_id}.yaml", f"{phase}.yaml") for phase in EVIDENCE_PHASES],
            pairs,
        )
        # The task's product files go back to the declaring gate's copies: the corrected oracle
        # must fail on code this task has not yet changed (ref-m04-363-2).
        restored = apply_restore(product_root, plan)
        info = {
            "task": task_id,
            "change": _change_id_from_dir(change_dir),
            "reopened": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "archived": archived,
            "restored": restored,
            "note": note or None,
        }
        _write_reopen_info(archive, info)
        # One record for the act: the task file, the evidence it moved, reopen.yaml and the
        # product files it put back - what the leash vouches for until the human commits.
        paths = {moved["path"]: moved["digest"], **_moved(product_root, pairs)}
        paths.update(receipts.digests_of(product_root, [archive / "reopen.yaml", *restored]))
        act: dict[str, Any] = {"verdict": "task", "status": "reopened", "id": task_id,
                               "task_from": moved.get("from"), "archive": _rel(product_root, archive)}
        if note:
            act["note"] = note
        change_status = None
        current = _load_yaml_mapping(change_dir / "change.yaml").get("status")
        if current in TASK_REOPEN_FROM:
            # FL-8: the task was blocked after the `implemented` gate. `next` sent it to Declare,
            # and `state --status declared` refused it - a task may not run behind its Change
            # either. The gate it passed has to be passed again with the new oracle, so the
            # Change returns to `declared`; only cancelling had led out.
            act["rewind"] = REWIND_TASK_REOPEN
            change_status = TASK_REOPEN_TO
        _record(change_dir, act=act, paths=paths, human_check=human_check, to=change_status)
    written = [rel, _rel(product_root, archive), *restored]
    if change_status:
        written.append(_rel(product_root, change_dir / "change.yaml"))
    ids = {"task": task_id, "from": moved.get("from")}
    return _result("task", "reopened", human_check, ids, written, change_status=change_status)


# Gaps a human can send back today, and where to: spec-gap needs the slice bounds Analyze
# writes (ref-m04-365-2: the missing catalogue row sat in a spec file no slice named);
# tasks-missing needs the claim routing Analyze writes (2026-10-27, an owner's service: three
# claims routed to a slice that got no task, though the other slices' tasks tested them) - or a
# slice Decompose then gives a task, which comes after Analyze too.
GAP_ROUTES = {"spec-gap": GAP_REOPEN_TO, "tasks-missing": GAP_REOPEN_TO}


def reopen_gap(
    change_dir: Path,
    gap: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human sends a Change whose Verify recorded a gap back to Analyze.

    ref-m04-365-2 (2026-10-11) and Fuse-Back J03 (2026-10-09): Verify recorded `spec-gap`
    honestly, the `converged` gate refused it, and no command led back - the queue chose Verify
    again and again. Reopening archives verification.md and the verification run under
    `reopened/verify.<n>/`, returns every slice to `draft` (so Specify passes over them again),
    and rewinds the Change to `analyzing` with a `gap-reopen` receipt the chain replays. Analyze
    then gets a pass that names the gap; once the specification is accepted again the Core walks
    the gates the tasks had already passed.
    """
    if gap not in GAP_ROUTES:
        raise DecideError(
            f"--gap takes {', '.join(sorted(GAP_ROUTES))}; the gap '{gap}' has no Core route back yet"
        )
    _require_change_dir(change_dir, "--gap")
    _check_note(note)
    product_root = find_repo_root(change_dir)
    data = _load_yaml_mapping(change_dir / "change.yaml")
    current = data.get("status")
    if current not in GAP_REOPEN_FROM:
        raise DecideError(f"a gap is reopened from {sorted(GAP_REOPEN_FROM)}; the Change is '{current}'")
    recorded = verification_gap(change_dir)
    if recorded != gap:
        found = repr(recorded) if recorded else "no gap"
        raise DecideError(f"verification.md records {found}, not '{gap}'")
    human_check = _check_password(product_root, password_prompt)
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    with ProductMutationLock(product_root):
        archive, drafted = _rewind_to_specify(
            change_dir, product_root, change_id, human_check=human_check, current=str(current), gap=gap,
            note=note, to_status=GAP_ROUTES[gap], reset_delta=True,
        )
    written = [_rel(product_root, archive), *drafted, _rel(product_root, change_dir / "change.yaml")]
    ids = {"gap": gap, "from": current}
    return _result("gap", "reopened", human_check, ids, written, change_status=GAP_ROUTES[gap])


def _rewind_to_specify(
    change_dir: Path,
    product_root: Path,
    change_id: str,
    *,
    human_check: str,
    current: str,
    gap: str,
    note: str | None,
    to_status: str,
    reset_delta: bool,
    act: dict[str, Any] | None = None,
    paths: dict[str, str] | None = None,
) -> tuple[Path, list[str]]:
    """Send a Change back before Specify: what a reopened gap and a rejected accepted
    specification (owner decision R8, FL-6) share. The caller holds the mutation lock.

    Archives verification.md, the verification run and every Green and regression record under
    `reopened/verify.<n>/`, returns every slice to `draft` and every implemented task to
    `declared`, and rewinds the Change with a `gap-reopen` receipt the chain replays.
    """
    archive = _new_archive(change_dir, "verify")
    pairs: list[tuple[Path, Path]] = []
    archived = _move_into(
        archive,
        [
            (change_dir / "verification.md", "verification.md"),
            (change_dir / "evidence" / "verification" / "run.yaml", "run.yaml"),
        ],
        pairs,
    )
    # Green and regression predate the specification change Analyze and Specify will make,
    # and every gate checks them against the current tree: they go with the verification,
    # and the tasks are declared again - Implement re-records them on the code already there.
    for phase in ("green", "regression"):
        for record in sorted((change_dir / "evidence" / phase).glob("*.yaml")):
            target = archive / "evidence" / phase / record.name
            target.parent.mkdir(parents=True, exist_ok=True)
            record.replace(target)
            archived.append(f"evidence/{phase}/{record.name}")
            pairs.append((record, target))

    def core_rewrite(path: Path, fields: dict[str, Any], label: str) -> bool:
        # The record names these bytes, so the leash does not read the Core's rewrite as a hand
        # edit.
        try:
            text = path.read_text(encoding="utf-8")
            meta, _ = parse_frontmatter(text)
        except (OSError, FrontmatterParseError):
            return False
        if not isinstance(meta, dict) or all(meta.get(k) == v for k, v in fields.items()):
            return False
        atomic_replace(path, replace_frontmatter(text, fields).encode("utf-8"))
        return True

    drafted: list[str] = []
    for slice_file in sorted((change_dir / "slices").glob("*.md")):
        if core_rewrite(slice_file, {"status": "draft"}, slice_file.stem):
            drafted.append(_rel(product_root, slice_file))
    for task_file in sorted((change_dir / "tasks").glob("*.md")):
        try:
            tmeta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
        except (OSError, FrontmatterParseError):
            continue
        if isinstance(tmeta, dict) and tmeta.get("status") in {"implemented", "verified"}:
            if core_rewrite(task_file, {"status": "declared"}, task_file.stem):
                drafted.append(_rel(product_root, task_file))
    delta = change_dir / "spec-delta.md"
    if reset_delta and delta.is_file() and core_rewrite(delta, {"status": "proposed"}, "spec-delta"):
        drafted.append(_rel(product_root, delta))
    info = {
        "change": change_id,
        "gap": gap,
        "reopened": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "from": current,
        "archived": archived,
        "drafted": drafted,
        "note": note or None,
    }
    _write_reopen_info(archive, info)
    written = dict(paths or {})
    written.update(_moved(product_root, pairs))
    written.update(receipts.digests_of(product_root, [archive / "reopen.yaml", *drafted]))
    record = {
        "verdict": "spec" if gap == SPEC_REJECTED_GAP else "gap",
        "status": "rejected" if gap == SPEC_REJECTED_GAP else "reopened",
        "id": change_id,
        **(act or {}),
        "rewind": REWIND_SPEC_REJECTED if gap == SPEC_REJECTED_GAP else REWIND_GAP,
        "gap": gap,
        "archive": _rel(product_root, archive),
    }
    if note:
        record["note"] = note
    _record(change_dir, act=record, paths=written, human_check=human_check, to=to_status)
    return archive, drafted


_CHANGE_REF = re.compile(r"\bCHG-[0-9]{3,}(?:-[a-z0-9-]+)?\b")
_NOT_REPRODUCED_RED = frozenset({"not-reproduced", "already-green"})


def verification_outcome(change_dir: Path) -> str | None:
    """The verdict verification.md stands for, lower-cased, or None (fsm.verification_verdict:
    with several `- Outcome:` lines, the first that is not `converged`)."""
    from deltafuse.core.fsm import verification_verdict

    return verification_verdict(Path(change_dir))


def _not_reproduced_proof(change_dir: Path, current: str) -> str | None:
    """Why `not-reproduced` lacks its proof (docs/state-machine.md), or None.

    From Analyze the human's note is the diagnosis; from Declare a Red record shows the oracle
    did not fail; from Verify verification.md records the verdict.
    """
    if current in {"decomposed", "declaring", "declared", "implementing"}:
        for record in sorted((change_dir / "evidence" / "red").glob("*.yaml")):
            try:
                data = yaml.safe_load(record.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue
            if isinstance(data, dict) and data.get("result") in _NOT_REPRODUCED_RED:
                return None
        return "no Red record shows the defect did not reproduce (result not-reproduced or already-green)"
    if current in {"implemented", "verifying"} and verification_outcome(change_dir) != "not-reproduced":
        return "verification.md does not record `- Outcome: not-reproduced`"
    return None


def close_change(
    change_dir: Path,
    status: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human closes a Change without converging it: rejected, duplicate, superseded, not-reproduced.

    No command wrote these statuses: they were set by hand, archived with no check and lifted the
    `init --force` guard (df-gates #6). The verdict needs what docs/state-machine.md asks - a
    rationale (the note), the other Change for `duplicate`/`superseded`, the proof for
    `not-reproduced` - and records one `decide` record in the Change's journal, which names
    change.yaml as written and which `archive` and the upgrade guard check.
    """
    if status not in CLOSE_STATUSES:
        raise DecideError(f"--close takes --status {', '.join(sorted(CLOSE_STATUSES))}, got {status!r}")
    _require_change_dir(change_dir, "--close")
    _check_note(note)
    if not (note or "").strip():
        raise DecideError(f"--close --status {status} needs --note with the rationale; nothing was written")
    change_file = change_dir / "change.yaml"
    data = _load_yaml_mapping(change_file)
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    current = str(data.get("status"))
    # Owner decision R8 (FL-10): `rejected` and `superseded` close a Change from any status
    # before `converged` - the table says so for each. `_gate_reachable` would also step over an
    # in-flight status, which is right for a gate and wrong here: it let nothing through past
    # Specify, while that Change blocked `init --force`.
    if not can_transition(current, status):
        raise DecideError(
            f"a Change at '{current}' cannot become '{status}' (docs/state-machine.md); `rejected` and "
            "`superseded` close a Change from any status before `converged`"
        )
    if status in {"duplicate", "superseded"}:
        others = [ref for ref in _CHANGE_REF.findall(note or "") if ref != change_id]
        if not others:
            raise DecideError(f"--note must name the other Change (CHG-NNN) this one is {status} by")
    if status == "not-reproduced":
        missing = _not_reproduced_proof(change_dir, current)
        if missing:
            raise DecideError(f"cannot close as not-reproduced from '{current}': {missing}")
    product_root = find_repo_root(change_dir)
    human_check = _check_password(product_root, password_prompt)
    with ProductMutationLock(product_root):
        _record(
            change_dir,
            act={"verdict": CLOSE_VERDICT, "status": status, "id": change_id, "note": note.strip()},
            human_check=human_check,
            to=status,
        )
    return _result(
        "change", status, human_check, {"from": current}, [_rel(product_root, change_file)], change_status=status
    )


def latest_gap_reopen(change_dir: Path) -> dict[str, Any] | None:
    """The newest `reopened/verify.<n>/reopen.yaml`, with its `path` relative to the Change."""
    return _latest_run(change_dir, "verify")


def _walk_gates_after_gap(change_dir: Path) -> list[str]:
    """After a reopened gap's spec is accepted again: the gates the tasks had already passed.

    Every task was done before the gap was found; decomposed and declaring pass on what is on
    disk. The walk stops at the first gate that refuses - typically `implemented`, whose Green
    and regression predate the specification change and are re-run in Implement, as the queue
    then says.

    A `tasks-missing` gap pass that left a slice with no task leaves the walk to Decompose:
    walking `decomposed` and `declaring` on the old tasks closed Decompose before it could give
    that slice its task, which then could never be declared (df-gates #5).
    """
    from deltafuse.core.gates import Ctx, _decomposed_tasks

    product_root = find_repo_root(change_dir)
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    reopen = open_gap_reopen(change_dir, until_gate="converged")
    if reopen is None:
        return []
    if reopen.get("gap") == "tasks-missing" and _decomposed_tasks(Ctx(change_dir)) is not None:
        return []
    walked: list[str] = []
    for gate in ("decomposed", "declaring", "implemented"):
        try:
            advance_change(change_dir, gate)
        except TransitionError:
            break
        walked.append(gate)
    return walked


def apply_decision(
    start: Path | str,
    *,
    status: str,
    decision: str | None = None,
    spec: bool = False,
    task: str | None = None,
    gap: str | None = None,
    note: str | None = None,
    close: bool = False,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Write the human's recorded choice. Does not run from `next`.

    `password_prompt` is called only when the product has a Human Gate password;
    it is asked before the mutation lock, so a human typing holds nothing.
    """
    if close:
        if decision or spec or task or gap:
            raise DecideError("Pass exactly one of --decision, --spec, --task, --gap or --close")
        return close_change(Path(start).resolve(), status, note=note, password_prompt=password_prompt)
    if gap:
        if decision or spec or task:
            raise DecideError("Pass exactly one of --decision, --spec, --task or --gap")
        if status != "reopened":
            raise DecideError(f"--gap takes only --status reopened, got {status!r}")
        return reopen_gap(Path(start).resolve(), gap, note=note, password_prompt=password_prompt)
    if task:
        if decision or spec:
            raise DecideError("Pass exactly one of --decision, --spec or --task")
        if status == "reopened":
            return reopen_task(Path(start).resolve(), task, note=note, password_prompt=password_prompt)
        if note is not None:
            raise DecideError("--note goes only with --status reopened (--task or --gap) or with --close")
        if status != "cancelled":
            raise DecideError(f"--task takes only --status cancelled or reopened, got {status!r}")
        return cancel_task(Path(start).resolve(), task, password_prompt=password_prompt)
    if note is not None:
        raise DecideError("--note goes only with --status reopened (--task or --gap) or with --close")
    if status not in DECIDE_STATUSES:
        raise DecideError(f"status must be accepted or rejected, got {status!r}")
    if bool(decision) == bool(spec):
        raise DecideError("Pass exactly one of --decision or --spec")
    start_path = Path(start).resolve()
    if spec:
        _require_change_dir(start_path, "--spec")
        change_dir = start_path
        product_root = find_repo_root(change_dir)
        human_check = _check_password(product_root, password_prompt)
        with ProductMutationLock(product_root):
            delta = change_dir / "spec-delta.md"
            if not delta.is_file():
                raise DecideError(f"spec-delta.md is missing in {change_dir.as_posix()}")
            change_file = change_dir / "change.yaml"
            proposed = _load_yaml_mapping(change_file).get("status") == "specification-proposed"
            if not proposed and status == "accepted":
                # Proposing is what runs the machine checks on a spec delta
                # (transitions.set_artifact_status). A Change that never proposed
                # has had nothing checked, and recording the verdict first while
                # reporting the errors afterwards wrote an `accepted` receipt and
                # exited 0 - the same case that check was added for: a format
                # error in front of the human, who can neither accept it nor fix
                # it. Rejection is deliberately not guarded: a human must always
                # be able to say no.
                pre_errors = check_gate(
                    change_dir,
                    "specified",
                    assume_status="specification-proposed",
                    human=False,
                )
                raise DecideError(
                    "this Change never reached 'specification-proposed', so there is no "
                    "proposal for the Human Gate to answer; nothing was written - the Worker "
                    "proposes with `deltafuse state <change-dir> --change --status "
                    "specification-proposed`"
                    + (
                        "; the proposal will be refused until these are fixed: "
                        + "; ".join(pre_errors)
                        if pre_errors
                        else ""
                    )
                )
            try:
                text = replace_frontmatter(delta.read_text(encoding="utf-8"), {"status": status})
            except FrontmatterParseError as ex:
                raise DecideError(f"spec-delta.md: {ex}") from ex

            written = [_rel(product_root, delta)]
            change_id = _change_id_from_dir(change_dir)
            act: dict[str, Any] = {"verdict": "spec", "status": status, "id": change_id or change_dir.name}
            if status == "accepted":
                # Owner decision R3 (FL-13): the verdict is on the text of the cited requirements,
                # not only on the list of anchors in spec-delta.md.
                from deltafuse.core.spec_acceptance import cited_spec_refs, section_digests

                act["spec_sections"] = section_digests(product_root, cited_spec_refs(change_dir))
            before = delta.read_bytes()
            atomic_replace(delta, text.encode("utf-8"))
            paths = {written[0]: receipts.content_digest(text.encode("utf-8"))}
            change_status = None
            try:
                if status == "accepted" and proposed:
                    # A-4: the acceptance answers the drafts this Change routes into as well - the
                    # `specified` gate checks exactly those - so the Core makes them active here.
                    from deltafuse.core.analyze import routing_primary_capabilities
                    from deltafuse.core.capability import CATALOG_REL, CapabilityError, activate_capabilities

                    try:
                        activated = activate_capabilities(product_root, routing_primary_capabilities(change_dir))
                    except CapabilityError as ex:
                        raise DecideError(f"spec accepted, but the capability catalog was not updated: {ex}") from ex
                    if activated:
                        act["capabilities"] = sorted(k.split("#", 1)[1] for k in activated if "#" in k)
                        paths.update(activated)
                        written.append(CATALOG_REL)
                current = str(_load_yaml_mapping(change_file).get("status"))
                if status == "rejected" and current in SPEC_REJECT_FROM:
                    # Owner decision R8 (FL-6): the verdict was recorded and nothing else happened -
                    # the Change went on to Implement on a specification the human had rejected.
                    archive, drafted = _rewind_to_specify(
                        change_dir, product_root, change_id or change_dir.name, human_check=human_check,
                        current=current, gap=SPEC_REJECTED_GAP, note=None, to_status=SPEC_REJECT_TO,
                        reset_delta=False, act=act, paths=paths,
                    )
                    change_status = SPEC_REJECT_TO
                    written += [_rel(product_root, archive), *drafted, _rel(product_root, change_file)]
                elif status == "rejected" and proposed:
                    # The rejected proposal returns to analyzed in the verdict's own record, like
                    # every other Core status write (roadmap item 1: it was a bare write).
                    _record(change_dir, act=act, paths=paths, human_check=human_check, to="analyzed")
                    change_status = "analyzed"
                    written.append(_rel(product_root, change_file))
                else:
                    _record(change_dir, act=act, paths=paths, human_check=human_check)
            except DecideError:
                if change_status is None:
                    atomic_replace(delta, before)  # no verdict without its record
                raise

        # The accepted verdict moves the Change through advance_change, which
        # journals the transition receipt the chain replay requires. Writing
        # 'specified' into change.yaml directly left a status with no receipt:
        # every later Core command then refused the chain, and no step existed
        # to repair it. advance_change takes the mutation lock itself, and the
        # lock is not reentrant, so this runs after the block above.
        gate_errors: list[str] = []
        transition_failed = False
        if status == "accepted":
            if proposed:
                try:
                    advance_change(change_dir, "specified")
                except TransitionError as ex:
                    # The acceptance is recorded, but the Change did not move.
                    # Reporting success here left the same Human Gate showing
                    # forever; the caller must see that the click did not land.
                    gate_errors = [str(ex)]
                    transition_failed = True
                else:
                    change_status = "specified"
                    written.append(_rel(product_root, change_file))
                    walked = _walk_gates_after_gap(change_dir)
                    if walked:
                        change_status = GATE_TARGETS[walked[-1]]
            else:
                gate_errors = check_gate(change_dir, "specified")
        return _result(
            "spec",
            status,
            human_check,
            {},
            written,
            ok=not transition_failed,
            change_status=change_status,
            gate_errors=gate_errors,
        )

    product_root = load_product_root(start_path)
    human_check = _check_password(product_root, password_prompt)
    with ProductMutationLock(product_root):
        dec_path = find_decision_file(product_root, str(decision))
        try:
            meta, _ = parse_frontmatter(dec_path.read_text(encoding="utf-8"))
        except FrontmatterParseError as ex:
            raise DecideError(f"{dec_path.name}: {ex}") from ex
        if meta.get("status") != "proposed":
            raise DecideError(
                f"{dec_path.name} status is '{meta.get('status')}', expected proposed"
            )
        change_id = _optional_change_id(meta.get("change"))
        new_text = replace_frontmatter(dec_path.read_text(encoding="utf-8"), {"status": status})

        written = [_rel(product_root, dec_path)]
        dec_id = meta.get("id") if isinstance(meta.get("id"), str) else dec_path.stem
        before = dec_path.read_bytes()
        atomic_replace(dec_path, new_text.encode("utf-8"))
        paths = {written[0]: receipts.content_digest(new_text.encode("utf-8"))}
        act = {"verdict": "decision", "status": status, "id": dec_id}
        change_dir = None
        if change_id and (start_path / "change.yaml").is_file():
            change_dir = start_path
        elif change_id:
            changes = product_root / "docs" / "changes"
            if changes.is_dir():
                for pkg in sorted(p.parent for p in changes.glob("*/change.yaml")):
                    data = _load_yaml_mapping(pkg / "change.yaml")
                    if data.get("id") == change_id:
                        change_dir = pkg
                        break
        change_status = None
        try:
            if change_dir is not None and change_id:
                # V3-FIX-009: the unblock is part of the verdict's one record, status written second.
                change_status = "analyzing" if _unblocks(product_root, change_id, change_dir) else None
                _record(change_dir, act=act, paths=paths, human_check=human_check, to=change_status)
                if change_status:
                    written.append(_rel(product_root, change_dir / "change.yaml"))
            elif receipts.find_change_dir(product_root, change_id) is not None:
                # The Decision's Change is archived: its journal still holds the verdict.
                _record(receipts.find_change_dir(product_root, change_id), act=act, paths=paths,
                        human_check=human_check)
            else:
                # No Change: a product-level record (3.4 П1), a file of its own.
                receipts.write_product_record(
                    product_root, kind="decide", act=act, paths=paths, by="human", human_check=human_check
                )
        except (DecideError, ReceiptError, OSError) as ex:
            if change_status is None:
                atomic_replace(dec_path, before)  # no verdict without its record
            raise DecideError(f"the human's verdict was not recorded, nothing changed: {ex}") from ex
        return _result("decision", status, human_check, {"decision": dec_id}, written, change_status=change_status)
