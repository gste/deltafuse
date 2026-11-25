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

from deltafuse.core.fsm import find_repo_root, verification_gap
from deltafuse.core import gates, gate_password, receipts
from deltafuse.core.receipts import ReceiptError
from deltafuse.core.queue import load_product_root
from deltafuse.core.task_snapshot import apply_restore, restore_plan
from deltafuse.core.transitions import (
    CLOSE_STATUSES,
    CLOSE_VERDICT,
    TransitionError,
    _artifact_file,
    record_decide,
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


def who_decides(product_root: Path) -> str:
    """Who decided (3.4 П5, owner's decision 4): `git config user.name` and `user.email` where `decide` runs;
    without git, the user of the operating system. An attribution for people, not a check of identity - the
    Human Gate password is the check (`human_check`)."""
    import getpass
    import subprocess

    def git(key: str) -> str:
        try:
            out = subprocess.run(["git", "config", key], cwd=product_root, capture_output=True, text=True,
                                 timeout=10)
        except (OSError, subprocess.SubprocessError):
            return ""
        return out.stdout.strip() if out.returncode == 0 else ""

    name, email = git("user.name"), git("user.email")
    if name or email:
        return f"{name} <{email}>".strip() if email else name
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - no user name known to the OS
        return "unknown"


def _record(change_dir: Path, **kwargs: Any) -> dict[str, Any]:
    """The one `decide` record of this act (transitions.record_decide), naming who decided."""
    kwargs.setdefault("who", who_decides(find_repo_root(change_dir)))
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


def _fold(change_dir: Path) -> gates.Fold:
    state = gates.fold(change_dir)
    if state.chain_errors:
        raise DecideError(f"the journal of {state.change_id} is damaged, nothing was written: "
                          + "; ".join(state.chain_errors[:3]))
    if state.closed is not None or state.archived is not None:
        raise DecideError(f"{state.change_id} is closed; nothing was written")
    return state


def cancel_task(
    change_dir: Path,
    task: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human cancels a task: what it promised is dropped from the Change.

    The Worker cannot; a task it cannot do it reports with `done --blocked`, and this is one of the
    human's answers to that halt. 3.4 П9: the verdict is the record - no status is written.
    """
    _require_change_dir(change_dir, "--task")
    _check_note(note)
    if not (note or "").strip():
        raise DecideError('cancelling a task needs the reason: --note "<why>"; nothing was written')
    product_root = find_repo_root(change_dir)
    try:
        task_file, task_id = _artifact_file(change_dir / "tasks", task, "task")
    except TransitionError as ex:
        raise DecideError(str(ex)) from ex
    _fold(change_dir)
    state_now = gates.Ctx(change_dir).task_state(task_id)
    if state_now == "implemented":
        raise DecideError(f"task {task_id} is implemented: its Green stands; nothing was written")
    human_check = _check_password(product_root, password_prompt)
    if state_now != "cancelled":
        with ProductMutationLock(product_root):
            _record(
                change_dir,
                act={"subject": f"task:{task_id}", "decision": "cancelled", "note": str(note).strip(),
                     "task_from": state_now},
                human_check=human_check,
            )
    rel = _rel(product_root, task_file)
    return _result("task", "cancelled", human_check, {"task": task_id, "from": state_now}, [rel])


REOPEN_NOTE_MAX = 4000
EVIDENCE_PHASES = ("red", "green")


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
    Implement and blocked the task. Reopening archives the task's evidence under
    `reopened/<task>.<n>/` (the frozen oracle goes with its Red record), puts its product files back
    as the declared gate found them, and records the verdict with `void_from: declared` (3.4 П9,
    section 3.5): `declared` and every later gate are recorded again, the task declared first.
    `note` is what the human passes on.
    """
    _require_change_dir(change_dir, "--task")
    _check_note(note)
    product_root = find_repo_root(change_dir)
    try:
        task_file, task_id = _artifact_file(change_dir / "tasks", task, "task")
    except TransitionError as ex:
        raise DecideError(str(ex)) from ex
    state = _fold(change_dir)
    if task_id not in state.blocked:
        raise DecideError(f"only a blocked task is reopened; {task_id} is not blocked (no standing `done --blocked`)")
    meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    plan, problems = restore_plan(product_root, change_dir, meta if isinstance(meta, dict) else {})
    if problems:
        raise DecideError("cannot reopen: " + "; ".join(problems) + "; nothing was written")
    human_check = _check_password(product_root, password_prompt)
    rel = _rel(product_root, task_file)
    was = gates.subject_digest(gates.Ctx(change_dir, state=state), "declare", task_id)
    with ProductMutationLock(product_root):
        archive = _new_archive(change_dir, task_id)
        pairs: list[tuple[Path, Path]] = []
        archived = _move_into(
            archive,
            [(change_dir / "evidence" / phase / f"{task_id}.yaml", f"{phase}.yaml") for phase in EVIDENCE_PHASES],
            pairs,
        )
        # The task's product files go back to the declared gate's copies: the corrected oracle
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
        # One record for the act: the evidence it moved, reopen.yaml and the product files it put
        # back - what the leash vouches for until the human commits.
        paths = _moved(product_root, pairs)
        paths.update(receipts.digests_of(product_root, [archive / "reopen.yaml", *restored]))
        act: dict[str, Any] = {"subject": f"task:{task_id}", "decision": "returned", "to": "declare",
                               "task": task_id, "task_from": "blocked", "archive": _rel(product_root, archive),
                               "void_from": "declared", "was": was}
        if note:
            act["note"] = note
        _record(change_dir, act=act, paths=paths, human_check=human_check)
    written = [rel, _rel(product_root, archive), *restored]
    return _result("task", "reopened", human_check, {"task": task_id, "from": "blocked"}, written)


# Gaps a human can send back today, and where to: spec-gap needs the slice bounds Analyze
# writes (ref-m04-365-2: the missing catalogue row sat in a spec file no slice named);
# tasks-missing needs the claim routing Analyze writes (2026-10-27, an owner's service: three
# claims routed to a slice that got no task, though the other slices' tasks tested them) - or a
# slice Decompose then gives a task, which comes after Analyze too.
GAP_ROUTES = {"spec-gap": "analyzed", "tasks-missing": "analyzed"}


def reopen_gap(
    change_dir: Path,
    gap: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human sends a Change whose Verify recorded a gap back to Analyze.

    ref-m04-365-2 (2026-10-11) and Fuse-Back J03 (2026-10-09): Verify recorded `spec-gap`
    honestly, the `converged` gate refused it, and no command led back. Reopening archives
    verification.md and every Green under `reopened/verify.<n>/`, and records the verdict with
    `void_from: analyzed` (3.4 П9): Analyze, each slice's Specify, the human's acceptance and
    Decompose are done again, the gates the facts still hold are recorded again by `done` (a Red
    stands, a Green is re-recorded).
    """
    if gap not in GAP_ROUTES:
        raise DecideError(
            f"--gap takes {', '.join(sorted(GAP_ROUTES))}; the gap '{gap}' has no Core route back yet"
        )
    _require_change_dir(change_dir, "--gap")
    _check_note(note)
    product_root = find_repo_root(change_dir)
    state = _fold(change_dir)
    if state.held.get("implemented") is None or state.held.get("converged") is not None:
        raise DecideError(
            f"a gap is reopened once `implemented` is recorded and before `converged`; the last gate of "
            f"{state.change_id} is {state.last_gate!r}"
        )
    recorded = verification_gap(change_dir)
    if recorded != gap:
        found = repr(recorded) if recorded else "no gap"
        raise DecideError(f"verification.md records {found}, not '{gap}'")
    human_check = _check_password(product_root, password_prompt)
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    with ProductMutationLock(product_root):
        archive = _archive_verification(
            change_dir, product_root, change_id, human_check=human_check, gap=gap, note=note,
            act={"subject": "routing", "decision": "returned", "to": "analyze", "gap": gap, "void_from": "analyzed",
                 "was": gates.subject_digest(gates.Ctx(change_dir, state=state), "analyze")},
        )
    written = [_rel(product_root, archive)]
    return _result("gap", "reopened", human_check, {"gap": gap, "from": state.last_gate}, written)


def _archive_verification(
    change_dir: Path,
    product_root: Path,
    change_id: str,
    *,
    human_check: str,
    gap: str,
    note: str | None,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
) -> Path:
    """What a reopened gap and a rejected accepted specification (R8, FL-6) share: verification.md
    and every Green go to `reopened/verify.<n>/` - they predate the specification change Analyze and
    Specify will make - and one `decide` record names them. The suite records stay: each is named by
    the tree it ran on (3.4 П3), so a later tree gets its own run. The caller holds the mutation lock."""
    archive = _new_archive(change_dir, "verify")
    pairs: list[tuple[Path, Path]] = []
    archived = _move_into(archive, [(change_dir / "verification.md", "verification.md")], pairs)
    for record in sorted((change_dir / "evidence" / "green").glob("*.yaml")):
        target = archive / "evidence" / "green" / record.name
        target.parent.mkdir(parents=True, exist_ok=True)
        record.replace(target)
        archived.append(f"evidence/green/{record.name}")
        pairs.append((record, target))
    info = {
        "change": change_id,
        "gap": gap,
        "reopened": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archived": archived,
        "note": note or None,
    }
    _write_reopen_info(archive, info)
    written = dict(paths or {})
    written.update(_moved(product_root, pairs))
    written.update(receipts.digests_of(product_root, [archive / "reopen.yaml"]))
    record = {**act, "archive": _rel(product_root, archive)}
    if note:
        record["note"] = note
    _record(change_dir, act=record, paths=written, human_check=human_check)
    return archive


_CHANGE_REF = re.compile(r"\bCHG-[0-9]{3,}(?:-[a-z0-9-]+)?\b")
_NOT_REPRODUCED_RED = frozenset({"not-reproduced", "already-green"})


def verification_outcome(change_dir: Path) -> str | None:
    """The verdict verification.md stands for, lower-cased, or None (fsm.verification_verdict:
    with several `- Outcome:` lines, the first that is not `converged`)."""
    from deltafuse.core.fsm import verification_verdict

    return verification_verdict(Path(change_dir))


def _not_reproduced_proof(change_dir: Path, state: gates.Fold) -> str | None:
    """Why `not-reproduced` lacks its proof (docs/state-machine.md), or None.

    From Analyze the human's note is the diagnosis; from Declare and Implement a Red record shows
    the oracle did not fail; once `implemented` is recorded, verification.md records the verdict.
    """
    if state.held.get("implemented") is not None:
        if verification_outcome(change_dir) != "not-reproduced":
            return "verification.md does not record `- Outcome: not-reproduced`"
        return None
    if state.held.get("decomposed") is not None:
        for record in sorted((change_dir / "evidence" / "red").glob("*.yaml")):
            try:
                data = yaml.safe_load(record.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue
            if isinstance(data, dict) and data.get("result") in _NOT_REPRODUCED_RED:
                return None
        return "no Red record shows the defect did not reproduce (result not-reproduced or already-green)"
    return None


def _close_allowed(status: str, state: gates.Fold) -> str | None:
    """Why the human may not close the Change with this status now (docs/state-machine.md), or None.

    `rejected` and `superseded` close a Change at any point before `converged` (owner decision R8);
    `duplicate` while its specification is not accepted; `not-reproduced` from Analyze on, except
    between Analyze and Decompose, where nothing was tried to reproduce it with."""
    if state.current is None:
        return "it converged; it is closed by its archive"
    held = state.held
    if status == "duplicate" and held.get("specified") is not None:
        return "`duplicate` closes a Change before its specification is accepted"
    if status == "not-reproduced":
        if held.get("intake") is None:
            return "`not-reproduced` needs Intake closed first"
        if held.get("analyzed") is not None and held.get("decomposed") is None:
            return "`not-reproduced` needs a Red that did not fail (Declare) or the human's note in Analyze"
    return None


def close_change(
    change_dir: Path,
    status: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human closes a Change without converging it: rejected, duplicate, superseded, not-reproduced.

    The verdict needs what docs/state-machine.md asks - a rationale (the note), the other Change for
    `duplicate`/`superseded`, the proof for `not-reproduced` - and is one `decide` record; the Core
    then moves the Change to the archive (3.4 П9, decision 1) with its `archive` record.
    """
    from deltafuse.core.archiver import ArchivalError, archive_change

    if status not in CLOSE_STATUSES:
        raise DecideError(f"--close takes --status {', '.join(sorted(CLOSE_STATUSES))}, got {status!r}")
    _require_change_dir(change_dir, "--close")
    _check_note(note)
    if not (note or "").strip():
        raise DecideError(f"--close --status {status} needs --note with the rationale; nothing was written")
    change_id = _change_id_from_dir(change_dir) or change_dir.name
    state = _fold(change_dir)
    refused = _close_allowed(status, state)
    if refused:
        raise DecideError(f"{change_id} cannot be closed as '{status}': {refused}; nothing was written")
    if status in {"duplicate", "superseded"}:
        others = [ref for ref in _CHANGE_REF.findall(note or "") if ref != change_id]
        if not others:
            raise DecideError(f"--note must name the other Change (CHG-NNN) this one is {status} by")
    if status == "not-reproduced":
        missing = _not_reproduced_proof(change_dir, state)
        if missing:
            raise DecideError(f"cannot close as not-reproduced: {missing}")
    product_root = find_repo_root(change_dir)
    human_check = _check_password(product_root, password_prompt)
    with ProductMutationLock(product_root):
        _record(
            change_dir,
            act={"subject": CLOSE_VERDICT, "decision": "closed", "reason": status, "note": note.strip()},
            human_check=human_check,
        )
        try:
            dest = archive_change(change_dir)
        except ArchivalError as ex:
            # The verdict stands; `deltafuse done <change-dir>` finishes the move (FL-15).
            raise DecideError(f"closed as '{status}', but the move to the archive failed: {ex}") from ex
    return _result(
        "change", status, human_check, {"from": state.last_gate}, [_rel(product_root, dest)], change_status=status
    )


PLAN_STATUSES = ("accepted", "rejected")


def decide_plan(
    change_dir: Path,
    status: str,
    *,
    note: str | None = None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human's verdict on a Change's write set (3.4 П2, the `plan` Human Gate, М7).

    Accepted: only when `decomposed.plan` is the first requirement that does not hold (the product sets
    `workflow.human_gates: [spec, plan]`); the verdict names the digest of the set it accepted, and the
    gates that now hold are recorded by the loop `done` runs (by the human). A set that changes after
    the verdict is no longer the one accepted. Rejected: from Decompose on, with or without the `plan`
    gate (B-8's way back to Decompose, owner's decision 6): `void_from: decomposed` - Decompose's bit
    and every later gate are void, the Writer takes tasks again, and the note is in the instruction."""
    from deltafuse.core.protocol import Refused, record_gates

    if status not in PLAN_STATUSES:
        raise DecideError(f"--plan takes --status accepted or rejected, got {status!r}")
    _require_change_dir(change_dir, "--plan")
    _check_note(note)
    product_root = find_repo_root(change_dir)
    state = _fold(change_dir)
    ctx = gates.Ctx(change_dir, state=state)
    act: dict[str, Any] = {"subject": "plan", "decision": "accepted" if status == "accepted" else "returned"}
    if note:
        act["note"] = note.strip()
    if status == "accepted":
        answer = gates.first_unmet(ctx)
        if answer is None or answer.id != "decomposed.plan":
            named = answer.id if answer is not None else f"the current gate {state.current!r}"
            raise DecideError(f"there is no plan for the Human Gate to answer: {named} comes first; nothing was written")
        act["write_set_digest"] = act["was"] = gates.write_set_now(ctx)["digest"]
    else:
        if not note or not note.strip():
            raise DecideError('rejecting a plan needs the reason for Decompose: --note "<why>"')
        if state.held.get("specified") is None:
            raise DecideError(f"the Change has no plan to reject yet (current gate {state.current!r}); nothing was written")
        act.update({"to": "decompose", "void_from": "decomposed", "was": gates.subject_digest(ctx, "decompose")})
    human_check = _check_password(product_root, password_prompt)
    recorded: list[str] = []
    gate_errors: list[str] = []
    with ProductMutationLock(product_root):
        _record(change_dir, act=act, human_check=human_check)
        if status == "accepted":
            try:
                recorded = record_gates(change_dir, by="human", who=who_decides(product_root))
            except Refused as ex:
                gate_errors = ex.errors
    return _result(
        "plan", status, human_check, {"recorded": recorded}, [_rel(product_root, change_dir / receipts.JOURNAL)],
        ok=not gate_errors, change_status=gates.fold(change_dir).last_gate, gate_errors=gate_errors,
    )


ALLOW_NOTE_MAX = 4000


def _allowed_files(product_root: Path, raw: str) -> list[str]:
    """The product files one `--allow` argument names: a file (present or deleted), or every file of a
    directory as it is now. A glob is refused: an allowance is for bytes, not for a pattern."""
    from deltafuse.core.layout import PathRefused, product_relpath

    if any(ch in raw for ch in "*?["):
        raise DecideError(f"--allow takes files, not a glob: '{raw}'; name each file (a directory is expanded)")
    try:
        rel = product_relpath(raw, product_root, resolve=True)
    except PathRefused as ex:
        raise DecideError(f"--allow: {ex}") from None
    target = product_root / rel
    if target.is_dir():
        found = sorted(
            p.relative_to(product_root).as_posix() for p in target.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(product_root).parts
        )
        if not found:
            raise DecideError(f"--allow: the directory '{rel}' holds no file")
        return found
    return [rel]


def _allow_refusal(rel: str) -> str | None:
    """What an allowance never covers: the pin, the Core-owned files, the Core's records."""
    from deltafuse.core.leash import CORE_OWNED, LOCK_REL

    if rel == LOCK_REL:
        return "the pin (.deltafuse/lock.yaml) is changed only by `deltafuse init`, its removal only by the human"
    if rel.startswith(".deltafuse/") and rel.split("/", 1)[1] in CORE_OWNED:
        return "a Core-owned file is written only by the Core"
    if receipts.record_path_kind(rel) is not None:
        return "the Core's records are written only by the Core"
    return None


def allow_paths(
    start: Path | str,
    paths: list[str],
    *,
    note: str | None,
    password_prompt: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The human's allowance (3.4 П2): these files, with these bytes (or their removal), are changed
    outside any Change. One product-level `allow` record vouches for them: the leash's scope (the
    hook, CI, `done`), the phases at the gates and the guard of the human's settings pass them while
    the bytes stay the same. It replaces `git commit --no-verify` for a human's own commit."""
    product_root = load_product_root(Path(start).resolve())
    if not note or not note.strip():
        raise DecideError('--allow needs the reason: --note "<why>"')
    if len(note) > ALLOW_NOTE_MAX:
        raise DecideError(f"--note is longer than {ALLOW_NOTE_MAX} characters")
    files: list[str] = []
    for raw in paths:
        files += [rel for rel in _allowed_files(product_root, raw) if rel not in files]
    refused = [f"'{rel}': {why}" for rel in files if (why := _allow_refusal(rel)) is not None]
    if refused:
        raise DecideError("--allow cannot cover " + "; ".join(refused) + "; nothing was written")
    human_check = _check_password(product_root, password_prompt)
    allowed = {rel: receipts.file_digest(product_root / rel) for rel in files}
    act: dict[str, Any] = {"subject": "allow", "decision": "accepted", "note": note.strip()}
    from deltafuse.core.spec_acceptance import ANCHORS, is_anchor_file, sections_now

    spec_files = [rel for rel in files if is_anchor_file(rel)]
    if spec_files:
        # 3.4 П10 (owner's decision 2): the sections of an allowed specification file as they are now - the
        # base a live Change's difference takes for that file from here on.
        act[ANCHORS] = sections_now(product_root, spec_files)
        # Allowances are read in the order of their time (seconds): a second one in the same second as the
        # last would be ambiguous, so it waits for the next.
        import time

        last = max((str(r.get("ts") or "") for r in receipts.product_records(product_root)
                    if r.get("kind") == "allow"), default="")
        while receipts.utc_now() <= last:
            time.sleep(0.05)
    with ProductMutationLock(product_root):
        try:
            target, _ = receipts.write_product_record(
                product_root, kind="allow", act=act, paths=allowed, by="human",
                human_check=human_check, who=who_decides(product_root),
            )
        except (ReceiptError, OSError) as ex:
            raise DecideError(f"the allowance was not recorded: {ex}") from ex
    record = _rel(product_root, target)
    result = _result("allow", "accepted", human_check, {"allowed": allowed}, [record])
    result["commit"] = (
        f"commit {record} together with these paths (`git add -f {record}` where .deltafuse/ is not tracked); "
        "other bytes of them need a new allowance"
    )
    return result


def latest_gap_reopen(change_dir: Path) -> dict[str, Any] | None:
    """The newest `reopened/verify.<n>/reopen.yaml`, with its `path` relative to the Change."""
    return _latest_run(change_dir, "verify")


def apply_decision(
    start: Path | str,
    *,
    status: str | None = None,
    allow: list[str] | None = None,
    decision: str | None = None,
    spec: bool = False,
    plan: bool = False,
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
    if allow:
        if decision or spec or task or gap or close or status is not None:
            raise DecideError("--allow goes alone, with --note: no --status, --decision, --spec, --task, --gap or --close")
        return allow_paths(start, list(allow), note=note, password_prompt=password_prompt)
    if status is None:
        raise DecideError("--status is required (except with --allow)")
    if plan:
        if decision or spec or task or gap or close:
            raise DecideError("Pass exactly one of --decision, --spec, --plan, --task, --gap or --close")
        return decide_plan(Path(start).resolve(), status, note=note, password_prompt=password_prompt)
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
        if status != "cancelled":
            raise DecideError(f"--task takes only --status cancelled or reopened, got {status!r}")
        return cancel_task(Path(start).resolve(), task, note=note, password_prompt=password_prompt)
    if note is not None:
        raise DecideError("--note goes with --task, --gap, --plan or --close, not with --spec or --decision")
    if status not in DECIDE_STATUSES:
        raise DecideError(f"status must be accepted or rejected, got {status!r}")
    if bool(decision) == bool(spec):
        raise DecideError("Pass exactly one of --decision or --spec")
    start_path = Path(start).resolve()
    if spec:
        return _decide_spec(start_path, status, password_prompt)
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
        act = {"subject": f"decision:{dec_id}", "decision": status}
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
                _record(change_dir, act=act, paths=paths, human_check=human_check)
            elif receipts.find_change_dir(product_root, change_id) is not None:
                # The Decision's Change is archived: its journal still holds the verdict.
                _record(receipts.find_change_dir(product_root, change_id), act=act, paths=paths,
                        human_check=human_check)
            else:
                # No Change: a product-level record (3.4 П1), a file of its own.
                receipts.write_product_record(
                    product_root, kind="decide", act=act, paths=paths, by="human", human_check=human_check,
                    who=who_decides(product_root),
                )
        except (DecideError, ReceiptError, OSError) as ex:
            if change_status is None:
                atomic_replace(dec_path, before)  # no verdict without its record
            raise DecideError(f"the human's verdict was not recorded, nothing changed: {ex}") from ex
        return _result("decision", status, human_check, {"decision": dec_id}, written, change_status=change_status)


def _decide_spec(change_dir: Path, status: str, password_prompt: Callable[[], str] | None) -> dict[str, Any]:
    """The human's verdict on the specification (3.4 П9).

    Accepted: only when `specified.verdict` is the first requirement that does not hold - every slice
    specified, the delta through the machine checks - the verdict is recorded on spec-delta.md's
    bytes and the sections it cites (R3), the drafts it routes into become active (A-4), and the
    gates that now hold are recorded by the loop `done` runs (by the human). Rejected: at any point
    from Specify until `converged`; the record voids `specified` on (decision 4: each slice is
    specified again), and past `specified` verification.md and the Green records go
    to `reopened/` as they predate the specification that follows (R8, FL-6). A human can always
    say no; spec-delta.md itself is never rewritten.
    """
    from deltafuse.core.protocol import Refused, record_gates

    _require_change_dir(change_dir, "--spec")
    product_root = find_repo_root(change_dir)
    state = _fold(change_dir)
    # 3.4 П4: a Change whose requirements stand may have no spec-delta.md; the verdict records it absent.
    delta = change_dir / "spec-delta.md"
    ctx = gates.Ctx(change_dir, state=state)
    if status == "accepted":
        answer = gates.first_unmet(ctx)
        if state.current != "specified" or answer is None or answer.id != "specified.verdict":
            if state.current == "specified" and not gates.spec_verdict_needed(ctx):
                why = ("nothing to accept: the Change's difference to the specification is empty and no claim of "
                       "its request expects a new behaviour, so Specify closes without the human")
            elif answer is None or state.current != "specified":
                why = f"the Change is not at its specification (current gate {state.current!r})"
            else:
                why = f"{answer.id} comes first: " + "; ".join(answer.outcome.errors or [answer.outcome.instruction])
            raise DecideError(f"there is no specification for the Human Gate to answer yet - {why}; nothing was written")
    elif state.current not in gates.GATES[gates.gate_index("specified"):]:
        raise DecideError(f"the Change has no specification to reject yet (current gate {state.current!r})")
    human_check = _check_password(product_root, password_prompt)
    change_id = state.change_id
    rel = _rel(product_root, delta)
    written = [rel] if delta.is_file() else []
    act: dict[str, Any] = {"subject": "spec", "decision": "accepted" if status == "accepted" else "returned",
                           "was": gates.subject_digest(ctx, "specify")}
    paths = {rel: receipts.file_digest(delta)}
    gate_errors: list[str] = []
    recorded: list[str] = []
    with ProductMutationLock(product_root):
        if status == "accepted":
            # 3.4 П10 (section 2.4): the verdict is on the difference the Core computed and spec-delta.md's
            # prose; owner decision R3 (FL-13): and on the text of every section it and the slices cite.
            from deltafuse.core.spec_acceptance import cited_spec_refs, difference, section_digests

            diff = difference(change_dir, product_root) or {}
            act["delta"] = diff
            act["spec_sections"] = section_digests(product_root, cited_spec_refs(change_dir, diff))
            # A-4: the acceptance answers the drafts this Change routes into as well.
            from deltafuse.core.analyze import routing_primary_capabilities
            from deltafuse.core.capability import CATALOG_REL, CapabilityError, activate_capabilities

            try:
                activated = activate_capabilities(product_root, routing_primary_capabilities(change_dir))
            except CapabilityError as ex:
                raise DecideError(f"the capability catalog was not updated, nothing was written: {ex}") from ex
            if activated:
                act["capabilities"] = sorted(k.split("#", 1)[1] for k in activated if "#" in k)
                paths.update(activated)
                written.append(CATALOG_REL)
            _record(change_dir, act=act, paths=paths, human_check=human_check)
            try:
                recorded = record_gates(change_dir, by="human", who=who_decides(product_root))
            except Refused as ex:
                # The verdict is recorded; the gate is not - `deltafuse done` records it once the
                # write leash passes. The click landed, the gate did not: say so.
                gate_errors = ex.errors
        else:
            act.update({"to": "specify", "void_from": "specified"})
            if state.held.get("specified") is not None:
                archive = _archive_verification(
                    change_dir, product_root, change_id, human_check=human_check, gap="spec-rejected", note=None,
                    act=act, paths=paths,
                )
                written.append(_rel(product_root, archive))
            else:
                _record(change_dir, act=act, paths=paths, human_check=human_check)
    return _result(
        "spec", status, human_check, {"recorded": recorded}, written, ok=not gate_errors,
        change_status=gates.fold(change_dir).last_gate, gate_errors=gate_errors,
    )
