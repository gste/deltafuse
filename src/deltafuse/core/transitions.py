"""Core-owned lifecycle transitions (DF3-004).

The Worker writes Change artifacts but never confirms its own progress by
hand-editing status fields. ``advance`` is the single Core command that
validates a gate, applies the formal transition table atomically and records a
verifiable receipt. ``next`` and ``check-gate`` stay read-only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.artifact_lock import ProductMutationLock
from deltafuse.core.artifact_storage import atomic_write
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.fsm import (
    ALLOWED_CHANGE_TRANSITIONS,
    check_gate,
    can_transition,
    declared_red_errors,
    find_repo_root,
    frozen_oracle_errors,
    product_pin_errors,
)
from deltafuse.core import manifest, receipts

# Gate -> target status. Human Gates (intake via decide, specified via decide
# spec) are journaled by check_gate's own human-gate replay.
GATE_TARGETS: dict[str, str] = {
    "intake": "analyzing",
    "analyzed": "analyzed",
    "specified": "specified",
    "decomposed": "decomposed",
    "declaring": "declared",
    "implemented": "implemented",
    "converged": "converged",
}

# Gate -> statuses the transition may start from. The Worker-held states in
# between (implementing, verifying) are moved by advance too: the gate proves
# the outcome, the table proves the order.
GATE_ALLOWED_FROM: dict[str, set[str]] = {
    "intake": {"normalized"},
    "analyzed": {"normalized", "analyzing"},
    # analyzed: bug path, spec unchanged. specification-proposed: the Human
    # Gate path from docs/state-machine.md; check_gate still requires the
    # spec receipt that only `decide --spec` records.
    "specified": {"analyzed", "specification-proposed"},
    "decomposed": {"analyzed", "specified", "decomposed"},
    "declaring": {"decomposed", "declaring"},
    "implemented": {"declared", "implementing"},
    "converged": {"implemented", "verifying"},
}

TRANSITION_JOURNAL = "transitions.jsonl"

# The only status a Change may hold without a Core receipt: the scaffolded
# entry state written by `deltafuse init` / scaffold_change.
INITIAL_STATUS = "normalized"

# Statuses the journal must confirm explicitly: the gate targets themselves (V3-FIX-009). A
# Change past the initial state must carry the full receipt prefix for its status;
# hand-edited statuses are never evidence.
RECEIPTED_TARGETS = set(GATE_TARGETS.values())

# Statuses a Change may hold between receipts (Worker-held in-flight states);
# each must be one legal fsm step away from the last receipted status.
_INFLIGHT_STATUSES = {
    "specification-proposed",
    "declaring",
    "implementing",
    "verifying",
}

# Forward-lifecycle statuses a hand may never hold without journal coverage.
VALID_CHAIN_STATUSES = RECEIPTED_TARGETS | _INFLIGHT_STATUSES


class TransitionError(Exception):
    """Rejected or inconsistent lifecycle transition.

    `errors` holds the gate's own findings when a gate refused, one per item, so the command
    journal can tell a refusal that only waits for the human from the Worker's own errors.
    """

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = list(errors) if errors else [message]


def _gate_reachable(current: str | None, target: str) -> bool:
    """A gate closes from a resting status over the in-flight one between.

    No command writes 'declaring', 'implementing' or 'verifying' to a Change,
    so the gate from 'decomposed' to 'declared' has to step over 'declaring'
    (GATE_ALLOWED_FROM already lists 'decomposed'). q0 run 20260921T111852Z:
    `advance --gate declaring` failed on 'decomposed' -> 'declared' with every
    task declared and the gate passing - no Worker could get past it.
    """
    if can_transition(current, target):
        return True
    return any(
        can_transition(current, mid) and can_transition(mid, target)
        for mid in _INFLIGHT_STATUSES
    )


def _artifact_file(folder: Path, artifact_id: str, kind: str) -> tuple[Path, str]:
    """The task or slice file for `artifact_id`, and its canonical id.

    The decompose skill allows `TASK-NNN-<slug>.md` with frontmatter id
    `TASK-NNN`, and `deltafuse next` names tasks by that id. q0 run
    20260921T111852Z: `state --task TASK-002` was refused for
    `TASK-002-penalty-window.md` because only `<id>.md` was looked up.
    """
    known: dict[str, list[Path]] = {}
    for candidate in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            meta, _ = parse_frontmatter(candidate.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta_id = meta.get("id") if isinstance(meta, dict) else None
        if isinstance(meta_id, str):
            known.setdefault(meta_id, []).append(candidate)
    exact = folder / f"{artifact_id}.md"
    if exact.is_file():
        canonical = next((i for i, files in known.items() if exact in files), artifact_id)
        return exact, canonical
    matches = known.get(artifact_id, [])
    if len(matches) == 1:
        return matches[0], artifact_id
    if len(matches) > 1:
        names = ", ".join(p.name for p in matches)
        raise TransitionError(f"{kind} id {artifact_id} is declared by several files: {names}")
    raise TransitionError(
        f"{kind} file not found for id {artifact_id} in {folder}; "
        f"known {kind} ids: {', '.join(sorted(known)) or 'none'}"
    )


def transitions_path(product_root: Path) -> Path:
    """3.3's shared journal. Only `capability propose` still appends to it (until it records in
    its Change's journal); no reader of a Change's status reads it."""
    return product_root / ".deltafuse" / TRANSITION_JOURNAL


def _load_change_yaml(change_path: Path) -> dict[str, Any]:
    file = change_path / "change.yaml"
    if not file.is_file():
        raise TransitionError(f"change.yaml missing in {change_path}")
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except Exception as ex:
        raise TransitionError(f"failed to read change.yaml: {ex}") from ex
    if not isinstance(data, dict):
        raise TransitionError("change.yaml must be a mapping")
    return data


def _status_bytes(data: dict[str, Any], status: str) -> bytes:
    """change.yaml as it reads with `status` - the bytes a status write puts on disk."""
    return yaml.safe_dump({**data, "status": status}, sort_keys=False, allow_unicode=True).encode("utf-8")


def _write_change_status(change_path: Path, data: dict[str, Any], status: str) -> None:
    data["status"] = status
    atomic_write(change_path / "change.yaml", _status_bytes(data, status))


def _receipt(entry: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(entry, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def append_receipt(product_root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    """3.3's writer of transitions.jsonl, left to `capability propose` until it records in its
    Change's journal (3.4 П1, step 7)."""
    entry = dict(entry)
    entry.setdefault("recorded", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    entry["receipt"] = _receipt(entry)
    path = transitions_path(product_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def change_id_of(change_path: Path | str) -> str:
    """The Change's id as change.yaml names it, else its directory name."""
    try:
        data = _load_change_yaml(Path(change_path))
    except TransitionError:
        data = {}
    return str(data.get("id") or Path(change_path).name)


def change_records(change_path: Path | str) -> list[dict[str, Any]]:
    """The Core's records of one Change, oldest first: its own journal (core/receipts.py)."""
    return receipts.records(change_path)


def _rel(product_root: Path, path: Path) -> str:
    return receipts.rel_to(product_root, path)


def record_status_move(
    change_path: Path | str,
    *,
    kind: str,
    status: str,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    by: str = "worker",
    human_check: str = "none",
    data: dict[str, Any] | None = None,
    with_tree: bool = True,
) -> dict[str, Any]:
    """Record an act that moves the Change's own status, then write change.yaml.

    The record goes first and change.yaml second: a crash in between leaves the record as the
    source of truth (`resume_incomplete`). The record names the bytes of the new change.yaml and
    the tree as it is with them. The caller holds the product mutation lock.
    """
    change_path = Path(change_path)
    product_root = find_repo_root(change_path)
    if data is None:
        data = _load_change_yaml(change_path)
    change_id = str(data.get("id") or change_path.name)
    new = _status_bytes(data, status)
    rel = _rel(product_root, change_path / "change.yaml")
    written = dict(paths or {})
    written[rel] = receipts.content_digest(new)
    tree = manifest.record_tree(product_root, change_path, overrides={rel: written[rel]}) if with_tree else None
    record = receipts.append(
        change_path,
        change=change_id,
        kind=kind,
        act={**act, "from": data.get("status"), "to": status},
        paths=written,
        tree=tree,
        by=by,
        human_check=human_check,
    )
    _write_change_status(change_path, data, status)
    return record


def record_decide(
    change_path: Path | str,
    *,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    human_check: str = "none",
    to: str | None = None,
) -> dict[str, Any]:
    """One `decide` record for one act of the human (3.4 П1): every file it wrote, moved, restored
    or removed in `paths`; with ``to`` the Change's status moves too (record first, then
    change.yaml, with the tree). The caller holds the product mutation lock."""
    if to is not None:
        return record_status_move(
            change_path, kind="decide", status=to, act=act, paths=paths, by="human", human_check=human_check
        )
    return receipts.append(
        change_path, change=change_id_of(change_path), kind="decide", act=act, paths=paths, by="human",
        human_check=human_check,
    )


def verdict_stands(
    change_path: Path | str,
    *,
    rel: str,
    verdict: str,
    status: str,
    artifact: Path | None = None,
    artifact_id: str | None = None,
) -> bool:
    """The human's latest verdict on this file of the Change is this one, and the file is still what
    the verdict wrote (the latest `decide` record of the Change's journal naming the path)."""
    return receipts.verdict_stands(
        receipts.records(change_path), rel=rel, verdict=verdict, status=status, artifact=artifact,
        artifact_id=artifact_id,
    )


def record_change_status(
    change_path: Path | str, *, status: str, act: dict[str, Any], paths: dict[str, str] | None = None,
    human_check: str = "none",
) -> dict[str, Any]:
    """A status write of `decide` (an unblock, a rejected spec, a rewind, a close): one `decide`
    record, then change.yaml. The caller holds the product mutation lock."""
    return record_status_move(
        change_path, kind="decide", status=status, act=act, paths=paths, by="human", human_check=human_check
    )


def latest_transition(change_path: Path | str, gate: str) -> dict[str, Any] | None:
    """The Change's latest `gate` transition record, or None."""
    for row in reversed(change_records(change_path)):
        if row.get("kind") == "transition" and (row.get("act") or {}).get("gate") == gate:
            return row
    return None


def task_verdict(change_path: Path | str, task: str) -> str | None:
    """The human's latest verdict on this task of the Change (`cancelled`, `reopened`), or None."""
    return receipts.task_verdict(change_path, task)


def task_reopened(change_path: Path | str, task: str) -> bool:
    return task_verdict(change_path, task) == "reopened"


def intake_facts(change_path: Path | str) -> dict[str, Any]:
    """What the Core recorded when the Change left `normalized`: `intent`, and `spec`, the digest
    of the specification manifest then (stored in the Change, core/manifest.py).

    Audit 2026-11 (FL-1): the gates read "is this a bugfix" and "did the specification change"
    from here, not from change.yaml, which the Worker can rewrite. Empty when no transition of
    this Change left `normalized`.
    """
    for row in change_records(change_path):
        act = row.get("act") or {}
        if row.get("kind") == "transition" and act.get("from") == INITIAL_STATUS:
            return {"intent": act.get("intent"), "spec": (row.get("tree") or {}).get("spec")}
    return {}


# The human sends a Change whose Verify recorded a gap back to Analyze (`deltafuse decide
# <change> --gap spec-gap|tasks-missing --status reopened`); the chain replays it as a rewind.
GAP_REOPEN_FROM = frozenset({"implemented", "verifying"})
GAP_REOPEN_TO = "analyzing"


# The human rejects a specification already accepted (`deltafuse decide <change> --spec --status
# rejected` past `specified`): the Change returns to `analyzed` (owner decision R8, FL-6),
# replayed as a rewind like the others.
SPEC_REJECTED_GAP = "spec-rejected"
SPEC_REJECT_TO = "analyzed"
SPEC_REJECT_FROM = frozenset(
    {"specified", "decomposed", "declaring", "declared", "implementing", "implemented", "verifying"}
)
# The same set as the chain replay sees it: in-flight statuses hold no record of their own.
_SPEC_REJECT_CHAIN_FROM = frozenset({"specified", "decomposed", "declared", "implemented"})


# The human reopens a task blocked after the `implemented` gate (FL-8): the task is declared
# and implemented again, so the gate it had passed has to be passed again - the Change returns
# to `declared`, replayed as a rewind.
TASK_REOPEN_FROM = frozenset({"implemented", "verifying"})
TASK_REOPEN_TO = "declared"

# The rewinds a `decide` record names in `act.rewind`.
REWIND_GAP = "gap"
REWIND_SPEC_REJECTED = SPEC_REJECTED_GAP
REWIND_TASK_REOPEN = "task-reopen"
REWINDS = frozenset({REWIND_GAP, REWIND_SPEC_REJECTED, REWIND_TASK_REOPEN})


def rewind_of(row: dict[str, Any]) -> str | None:
    """`gap`, `spec-rejected` or `task-reopen` for a `decide` record that rewound the Change."""
    if row.get("kind") != "decide":
        return None
    rewind = (row.get("act") or {}).get("rewind")
    return rewind if rewind in REWINDS else None


def change_move(row: dict[str, Any]) -> tuple[Any, Any] | None:
    """(from, to) when the record wrote the Change's own status, else None."""
    kind, act = row.get("kind"), row.get("act") or {}
    if kind == "transition":
        return act.get("from"), act.get("to")
    if kind == "archive":
        return act.get("from"), ARCHIVED_STATUS
    if kind == "state" and act.get("artifact") == "change" and "field" not in act:
        return act.get("from"), act.get("to")
    if kind == "decide" and "to" in act:
        return act.get("from"), act.get("to")
    return None


def _rewind_target(row: dict[str, Any], current: str) -> str | None:
    """Where a rewind record legally takes the chain from `current`, or None."""
    rewind, to = rewind_of(row), (row.get("act") or {}).get("to")
    if rewind == REWIND_SPEC_REJECTED:
        return SPEC_REJECT_TO if current in _SPEC_REJECT_CHAIN_FROM and to == SPEC_REJECT_TO else None
    if rewind == REWIND_TASK_REOPEN:
        return TASK_REOPEN_TO if current == "implemented" and to == TASK_REOPEN_TO else None
    return GAP_REOPEN_TO if current in GAP_REOPEN_FROM and to == GAP_REOPEN_TO else None


def open_gap_reopen(change_path: Path | str, *, until_gate: str) -> dict[str, Any] | None:
    """The Change's latest rewind to Analyze or Specify (a reopened gap, a rejected accepted
    specification) as its `act`, unless a `until_gate` transition has followed it. A rejection
    lands on `analyzed`, so for that gate it is never open: Analyze has nothing to redo."""
    rows = change_records(change_path)
    for index in range(len(rows) - 1, -1, -1):
        rewind = rewind_of(rows[index])
        if rewind in (REWIND_GAP, REWIND_SPEC_REJECTED):
            later = rows[index + 1 :]
            if any(r.get("kind") == "transition" and (r.get("act") or {}).get("gate") == until_gate for r in later):
                return None
            if rewind == REWIND_SPEC_REJECTED and until_gate == "analyzed":
                return None
            return dict(rows[index].get("act") or {})
    return None


# Terminal statuses a Change reaches without converging. Each is the human's verdict, recorded
# by `deltafuse decide <change-dir> --close --status <status> --note "<rationale>"`: a status
# written by hand archived with no check and lifted the `init --force` guard (df-gates #6).
CLOSE_STATUSES = frozenset({"rejected", "duplicate", "superseded", "not-reproduced"})
CLOSE_VERDICT = "close"


def terminal_status_errors(product_root: Path, change_path: Path) -> list[str]:
    """Why the Change's non-converged terminal status is not the human's recorded verdict.

    Empty for any other status. The verdict counts while the `decide --close` record of the
    Change's journal is the latest verdict on change.yaml and still matches its bytes.
    """
    try:
        data = _load_change_yaml(change_path)
    except TransitionError:
        return []
    status = data.get("status")
    if status not in CLOSE_STATUSES:
        return []
    change_file = Path(change_path) / "change.yaml"
    rel = change_file.resolve().relative_to(Path(product_root).resolve()).as_posix()
    if verdict_stands(
        change_path,
        rel=rel,
        verdict=CLOSE_VERDICT,
        status=str(status),
        artifact_id=str(data.get("id") or Path(change_path).name),
        artifact=change_file,
    ):
        return []
    return [
        f"status '{status}' was not recorded by `deltafuse decide <change-dir> --close --status "
        f"{status} --note \"<why>\"`, the human's verdict; a hand-set terminal status is not "
        "evidence - restore change.yaml and ask the human"
    ]


# `deltafuse archive` records its own status write, so a package left in docs/changes/ with
# `archived` can be told from a hand edit (FL-12) and the move finished (FL-15).
ARCHIVED_STATUS = "archived"
ARCHIVE_GATE = "archive"


def _last_status_row(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((row for row in reversed(rows) if change_move(row) is not None), None)


def receipt_chain_errors(product_root: Path, change_path: Path) -> list[str]:
    """V3-FIX-009: fail-closed validation of the Change's own journal.

    First the chain itself (core/receipts.py): `seq` without a gap, each `prev` and `digest`
    right, every record of this Change. Then the replay: the recorded transitions and rewinds
    against the gate table from the initial state. Any status past the initial state must be
    reachable through the journal: a missing record, an out-of-order gate, or a status the
    journal does not reach is an error. Hand-edited statuses are never evidence.
    """
    try:
        data = _load_change_yaml(change_path)
    except TransitionError:
        return []  # package validation reports a missing or unreadable change.yaml
    change_id = str(data.get("id") or change_path.name)
    broken = receipts.chain_errors(change_path, change_id)
    if broken:
        return [f"{change_id}: {error}" for error in broken]
    status = data.get("status")
    if status == INITIAL_STATUS:
        return []
    if status in CLOSE_STATUSES:
        return terminal_status_errors(product_root, change_path)
    all_receipts = change_records(change_path)
    if status == ARCHIVED_STATUS:
        # FL-12: `archived` is written by `deltafuse archive` alone, after it moved the package
        # out of docs/changes/. Found there, it is a hand edit - or an archive interrupted, whose
        # record is then the journal's last word on the Change.
        last = _last_status_row(all_receipts)
        if last is not None and last.get("kind") == "archive":
            return []
        return [
            f"status '{status}' was not written by `deltafuse archive`: a hand-set status is not "
            "evidence - restore change.yaml to the status the journal ends at"
        ]
    if status == "blocked-on-decision":
        # A Change waits here for the human's answer to a proposed Decision, and `decide`
        # returns it to `analyzing`. FL-12: with no such Decision nothing ever unblocks it, and
        # the status was simply ignored - the queue went on handing out work.
        from deltafuse.core.integrity import list_proposed_decisions_for_change

        if list_proposed_decisions_for_change(str(change_id), Path(product_root)):
            return []
        return [
            f"status '{status}', but no proposed Decision is bound to this Change, so nothing can "
            "unblock it: a hand-set status is not evidence - restore change.yaml to 'analyzing'"
        ]
    if status not in VALID_CHAIN_STATUSES:
        # FL-12: no Core command writes any other status. It read as "nothing to check".
        return [
            f"status '{status}' is not one the Core writes to a Change: a hand-set status is not "
            "evidence - restore change.yaml to the status the journal ends at"
        ]

    transitions = [r for r in all_receipts if r.get("kind") == "transition"]
    if not all_receipts:
        return [
            f"status '{status}' requires a Core transition chain, but the Change's journal "
            f"({receipts.JOURNAL}) has no records; a hand-edited status is not evidence - rewind "
            "change.yaml to 'normalized' and re-run the gates via deltafuse advance"
        ]
    if not transitions:
        return [
            f"status '{status}' requires a Core transition chain, but the "
            "journal only holds auxiliary records; re-run the gates via "
            "deltafuse advance"
        ]

    errors: list[str] = []
    # Replay: each record must apply a known gate from a status the chain
    # has actually reached (the bugfix path legally skips 'specified').
    current = INITIAL_STATUS
    replay = [r for r in all_receipts if r.get("kind") == "transition" or rewind_of(r)]
    for i, row in enumerate(replay):
        act = row.get("act") or {}
        rewind = rewind_of(row)
        if rewind:
            target = _rewind_target(row, current)
            if target is None:
                errors.append(
                    f"{rewind} rewind at step {i + 1} goes from '{current}' to '{act.get('to')}'; "
                    f"only {sorted(GAP_REOPEN_FROM)} -> '{GAP_REOPEN_TO}' (a reopened gap), "
                    f"{sorted(_SPEC_REJECT_CHAIN_FROM)} -> '{SPEC_REJECT_TO}' (a rejected "
                    f"specification) and 'implemented' -> '{TASK_REOPEN_TO}' (a reopened task) are "
                    "Core rewinds"
                )
                break
            current = target
            continue
        gate = act.get("gate")
        target = GATE_TARGETS.get(gate or "")
        if target is None or act.get("to") != target:
            errors.append(
                f"transition {i + 1} in the journal is not a known Core gate "
                f"outcome: gate '{gate}' -> '{act.get('to')}'"
            )
            break
        allowed_from = GATE_ALLOWED_FROM.get(gate or "", set())
        # The replayed state decides, not the record's own `from`: a record whose `from`
        # merely matched the chain let one `normalized -> converged` line replay as a valid
        # chain (df-gates #8). `from` may be an in-flight status the gate also starts from.
        if current not in allowed_from:
            errors.append(
                f"Core transition chain is out of order at step {i + 1}: "
                f"gate '{gate}' cannot apply from the chain state "
                f"'{current}' (the record says '{act.get('from')}')"
            )
        current = target

    if errors:
        return errors

    # The early return above leaves only receipted and in-flight statuses here.
    if status in RECEIPTED_TARGETS:
        if current != status:
            errors.append(
                f"status '{status}' does not match the Core transition chain, "
                f"which ends at '{current}'; re-run: deltafuse advance"
            )
    elif status not in ALLOWED_CHANGE_TRANSITIONS.get(current, set()) and current != status:
        errors.append(
            f"status '{status}' is not reachable from the Core transition "
            f"chain, which ends at '{current}'"
        )
    last = _last_status_row(all_receipts)
    moved = change_move(last) if last is not None else None
    if status in RECEIPTED_TARGETS and moved is not None and moved[1] not in (status, current):
        errors.append(
            f"status '{status}' does not match the last status record '{moved[1]}' "
            f"(seq {last.get('seq')}); re-run: deltafuse advance"
        )
    return errors


def receipt_mismatch(product_root: Path, change_path: Path) -> str | None:
    """Non-None when change.yaml disagrees with the recorded Core receipts.

    V3-FIX-009: a missing journal is only acceptable for the initial state;
    any advanced status must be backed by the full receipt chain.
    """
    errors = receipt_chain_errors(product_root, change_path)
    return "; ".join(errors) if errors else None


def resume_incomplete(product_root: Path, change_path: Path, gate: str | None = None) -> dict[str, Any] | None:
    """Finish a transition whose record was written but whose change.yaml
    write never landed (crash between validation and write). Returns the
    resumed record, or None when there is nothing to resume.

    `gate` is the gate the caller asked for. FL-17: the pending write was finished whatever
    gate was named, so with the status rewound by hand `advance --gate converged` exited 0
    having applied `declaring`. A pending transition is finished only under its own name;
    asked for another gate, the Core refuses and says which one is pending.
    """
    data = _load_change_yaml(change_path)
    # Only a gate transition can be crash residue of `advance`. q0 run
    # 20260921T130115Z: the last record was `state` moving a task from
    # 'declared' to 'implemented' while the Change was 'declared'; the
    # matching 'from' was read as an unfinished advance.
    # The journal's last word on the Change's status must be that transition: a later rewind
    # (a reopened gap, a rejected specification, a reopened task) may land on its `from`.
    last = _last_status_row(change_records(change_path))
    if last is None or last.get("kind") != "transition":
        return None
    act = last.get("act") or {}
    if data.get("status") == act.get("to"):
        return None
    if data.get("status") != act.get("from"):
        return None  # hand-edited status, not a crash residue
    if gate is not None and act.get("gate") != gate:
        raise TransitionError(
            f"gate '{gate}' was not applied: change.yaml says '{data.get('status')}', but the journal's "
            f"last transition is gate '{act.get('gate')}' ({act.get('from')} -> {act.get('to')}). "
            "Either that advance was interrupted or the status was edited by hand; finish it with "
            f"`deltafuse advance <change-dir> --gate {act.get('gate')}`, then go on"
        )
    _write_change_status(change_path, data, act["to"])
    return last


# Gates that read coverage.yaml. The Core derives it from routing, slices,
# tasks and evidence, so it refreshes it itself before judging: a missing or
# stale mapping was a gate the Worker could only fix by running a Core command
# it had to remember (roadmap item 4: box B -> box A).
# `implemented` too: coverage.yaml carries the per-task evidence summary Verify reads.
COVERAGE_GATES = frozenset({"analyzed", "implemented", "converged"})


def _refresh_coverage(change_path: Path) -> None:
    from deltafuse.core.analyze import CoverageError, write_coverage

    if not (change_path / "routing.yaml").is_file():
        return
    try:
        write_coverage(change_path)
    except CoverageError:
        pass  # the gate names what is missing (a slice, a claim)


def _record_trace_warnings(change_path: Path) -> None:
    """P12 (workflow.trace_claims: warn, default off): the Core writes its own advisory
    findings at `converged`, not the Worker - a warning printed to stderr and never
    written anywhere is one the Verify skill can silently walk past. Written (even as an
    empty list) every time the gate closes while `warn` is set, so a claim fixed since the
    last pass does not leave a stale finding on record; not written at all when off."""
    from deltafuse.core.analyze import claim_trace_warnings
    from deltafuse.core.config import load_trace_claims_mode

    if load_trace_claims_mode(find_repo_root(change_path)) != "warn":
        return
    warnings = claim_trace_warnings(change_path)
    atomic_write(
        change_path / "evidence" / "verification" / "trace_warnings.yaml",
        yaml.safe_dump({"warnings": warnings}, sort_keys=False, allow_unicode=True).encode("utf-8"),
    )


def _change_dir(start: Path | str) -> tuple[Path, Path]:
    """The resolved Change directory and its product root, on the Core the product pins."""
    change_path = Path(start).resolve()
    if not change_path.is_dir():
        raise TransitionError(f"Change directory not found: {change_path}")
    product_root = find_repo_root(change_path)
    # FL-11, FW-10: `advance`, `state` and the intent write all start here.
    pin = product_pin_errors(product_root)
    if pin:
        raise TransitionError("the product's lock does not match: " + "; ".join(pin), errors=pin)
    return change_path, product_root


def _advanced(record: dict[str, Any], *, resumed: bool) -> dict[str, Any]:
    act = record.get("act") or {}
    return {"ok": True, **{k: act.get(k) for k in ("gate", "from", "to")}, "receipt": record["digest"],
            "resumed": resumed}


def advance_change(
    start: Path | str,
    gate: str,
    *,
    registry: Any | None = None,
) -> dict[str, Any]:
    """Validate a gate and apply its transition atomically (Core, no LLM).

    1. Journal entry (with receipt digest) is appended first.
    2. change.yaml status is updated second; a crash in between leaves the
       receipt as the source of truth and the next ``advance`` (or
       ``resume_incomplete``) completes the write.
    """
    gate = (gate or "").strip().lower()
    if gate not in GATE_TARGETS:
        raise TransitionError(
            f"unknown gate '{gate}'; expected one of {sorted(GATE_TARGETS)}"
        )
    change_path, product_root = _change_dir(start)

    if gate in COVERAGE_GATES:
        _refresh_coverage(change_path)

    with ProductMutationLock(product_root):
        # Crash residue from a previous advance: the receipt is authoritative,
        # so finishing the pending write completes the transition.
        resumed = resume_incomplete(product_root, change_path, gate)
        if resumed is not None:
            return _advanced(resumed, resumed=True)

        data = _load_change_yaml(change_path)
        change_id = data.get("id") or change_path.name
        current = data.get("status")
        target = GATE_TARGETS[gate]
        allowed_from = GATE_ALLOWED_FROM[gate]

        # V3-FIX-009: the existing receipt chain must be intact before this gate
        # may append to it — a hand-rewound or hand-advanced status halts here.
        chain_errors = receipt_chain_errors(product_root, change_path)
        if chain_errors:
            raise TransitionError(
                f"transition chain invalid: {'; '.join(chain_errors)}"
            )

        errors = check_gate(change_path, gate, registry=registry)
        if errors:
            raise TransitionError(f"gate '{gate}' failed: {'; '.join(errors)}", errors=errors)
        if current not in allowed_from:
            # A-11/B-7: the human's verdict applies `specified` (decide), so a Worker that ran
            # this gate afterwards was told only the allowed statuses; say where to go instead.
            already = (
                f"; the Change is already '{current}' - run `deltafuse next` for the next step"
                if current == target
                else ""
            )
            raise TransitionError(
                f"cannot apply gate '{gate}' from status '{current}'; "
                f"allowed: {sorted(allowed_from)}{already}"
            )
        if target != current and not _gate_reachable(current, target):
            raise TransitionError(
                f"transition table rejects '{current}' -> '{target}'"
            )

        # The write envelope is checked here, not left to a command the Worker may
        # never run (audit F7): advisory reports, enforce refuses before any receipt.
        from deltafuse.core.leash_run import leash_at_advance

        leash = leash_at_advance(change_path, product_root)
        if leash is not None and leash["mode"] == "enforce" and leash["violations"]:
            raise TransitionError(
                f"gate '{gate}' refused by the write leash (workflow.leash: enforce): "
                + "; ".join(leash["violations"]),
                errors=list(leash["violations"]),
            )

        if gate == "converged":
            _record_trace_warnings(change_path)

        act: dict[str, Any] = {"gate": gate}
        if current == INITIAL_STATUS:
            # Intake's own facts, read by every later gate instead of change.yaml (FL-1); the
            # specification as Intake left it is the record's `tree.spec`.
            act["intent"] = data.get("intent") if isinstance(data.get("intent"), str) else None
        copies: dict[str, str] = {}
        if gate == "declaring":
            # The tasks' product files before Implement, copied into the Change: a reopened
            # task is declared again against them (core/task_snapshot.py, ref-m04-363-2).
            from deltafuse.core.task_snapshot import declaring_paths, record_declaring_snapshot

            copies = record_declaring_snapshot(product_root, change_path)
            act["copied"] = declaring_paths(change_path)
        # Every record of a gate carries the manifest of the code, the specification and the
        # Change (`tree`): what Specify accepted, what Declare found, what changed in a step.
        record = record_status_move(
            change_path, kind="transition", status=target, act=act, paths=copies, data=data
        )

        result = _advanced(record, resumed=False)
        if leash is not None:
            result["leash"] = leash
        return result


# V3-FIX-010: Core-owned artifact status transitions. The Worker asks the Core
# (`deltafuse state`) instead of hand-editing task/slice/Change frontmatter.
TASK_STATUS_TRANSITIONS: dict[str, set[str]] = {
    # `blocked` stays reachable from `pending` on purpose: a task may hold its Red before it is set
    # `declared`, and green_attempt_error then says exactly what is missing (no Red, no Green
    # attempt) instead of a bare "cannot set status" (codebase audit 2026-10-22).
    "pending": {"declaring", "declared", "blocked", "cancelled", "superseded"},
    # cancelled, from `declaring` and `implementing` too (FL-16): the already-green halt and the
    # cancel hint send the human to `decide --task --status cancelled`, which exited 1 for a
    # task the Worker had left in either. Only the human cancels (HUMAN_TASK_STATUSES).
    "declaring": {"declared", "blocked", "cancelled", "superseded"},
    "declared": {"implementing", "implemented", "blocked", "cancelled", "superseded"},
    "implementing": {"implemented", "blocked", "cancelled"},
    "implemented": {"verified", "blocked"},
    # Only the human leaves `blocked` (decide --task): cancelling drops the task,
    # reopening (`pending`) sends it back to Declare with its old evidence archived.
    "blocked": {"cancelled", "pending"},
}

# Cancelling drops what a task promised, so it is the human's call: `deltafuse decide
# <change-dir> --task <id> --status cancelled`, behind the Human Gate password when the
# product has one. ref-m02-338 observation (2026-10-04): `deltafuse state` let the Worker
# cancel a pending task with no condition - a hard task could simply be dropped, and only
# the bench's hidden suite would notice.
HUMAN_TASK_STATUSES = frozenset({"cancelled"})


def human_cancel_hint(change_path: Path | str, task_id: str) -> str:
    return (
        f"cancelling a task drops what it promised, which is the human's decision: "
        f"`deltafuse decide {Path(change_path).as_posix()} --task {task_id} --status cancelled`. "
        "If the task cannot be done, record Green against its oracle as declared, then mark it "
        f"blocked with `deltafuse state <change-dir> --task {task_id} --status blocked`, say why, "
        "and stop"
    )


def human_unblock_hint(change_path: Path | str, task_id: str) -> str:
    where = Path(change_path).as_posix()
    return (
        f"task {task_id} is blocked, and only the human answers that halt: "
        f"`deltafuse decide {where} --task {task_id} --status cancelled` drops it, "
        f"`deltafuse decide {where} --task {task_id} --status reopened` sends it back to "
        "Declare. Stop and report why it is blocked"
    )


def _evidence_record(change_path: Path, phase: str, task_id: str) -> dict[str, Any] | None:
    """A task's evidence record for `phase` as a mapping, or None when unreadable or not one."""
    record = Path(change_path) / "evidence" / phase / f"{task_id}.yaml"
    try:
        data = yaml.safe_load(record.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def green_attempt_error(change_path: Path, product_root: Path, task_id: str) -> str | None:
    """Why the Worker may not block this task yet: no Green was tried against its Red.

    ref-v338-a-M01 (2026-10-20): the reference, reading the history of a reopened task, ran
    `deltafuse state --status blocked` "as a probe" before writing any code, and the run halted
    for the human with an oracle nobody had tried. Blocked says the declared oracle proved wrong;
    what proves it is a Green the Core recorded against that oracle, and the human reads it.
    """
    where = Path(change_path).as_posix()
    retry = (
        f"implement the product change and record Green with `deltafuse evidence {where} --phase green "
        f"--task {task_id} -- <test command>`; block only if that run shows the declared oracle itself "
        "is wrong - the Core keeps the failed Green record for the human"
    )
    red = _evidence_record(change_path, "red", task_id)
    if red is None:
        return (
            f"task {task_id} cannot be marked blocked: it has no Red record, so there is no declared "
            f"oracle to be wrong. Declare it first; then {retry}"
        )
    green = _evidence_record(change_path, "green", task_id)
    if green is not None:
        from deltafuse.core.evidence import evidence_stamp_error

        if evidence_stamp_error(green, Path(product_root)) is None and str(green.get("timestamp") or "") >= str(
            red.get("timestamp") or ""
        ):
            return None
    return f"task {task_id} cannot be marked blocked before a Green attempt against the oracle Red froze: {retry}"


# Statuses of Declare that a reopened task takes again after its Change has left Declare.
REOPENED_DECLARE_STATUSES = frozenset({"declaring", "declared"})
REOPENED_CHANGE_STATUSES = frozenset({"declared", "implementing"})


def red_result(change_path: Path, task_id: str) -> str | None:
    """The `result` of a task's Red record, or None when it has none."""
    result = (_evidence_record(change_path, "red", task_id) or {}).get("result")
    return str(result) if result else None


def supersede_errors(change_path: Path, task_id: str, meta: dict[str, Any]) -> list[str]:
    """Why a task may not become `superseded`, or nothing when it may.

    An already-green Red proves there is nothing to implement against the task's oracle:
    the implemented gate refuses it, and declare selected the task again and again (Gemma
    31B shakedown cls-g31g-m02b, 2026-10-04: a "verify the constraints" task whose
    constraints earlier tasks had already met, seven declare steps in a row, then the
    Worker hand-edited other tasks' Red records). Closing the whole Change as a no-op would
    have thrown away six tasks' work. A task that changes no requirement and whose oracle
    already passes is superseded by the work around it, and its test stays as regression
    (owner decision 2026-10-04). A task that promises a requirement delta is not: its
    oracle passing on unchanged code is a contradiction the human settles.
    """
    result = red_result(change_path, task_id)
    if result != "already-green":
        return [
            f"task {task_id} can be superseded only when its Red record is already-green "
            f"(found: {result or 'no Red record'}); declare it first"
        ]
    delta = str(meta.get("requirement_delta") or "").strip().lower()
    if delta != "none":
        return [
            f"task {task_id} promises requirement_delta '{delta or 'unset'}', yet its Red "
            "already passes on unchanged code: that is the human's to settle - cancel the "
            "task if the behavior already exists, or delete its Red record and declare it again"
        ]
    return []


def already_green_advice(change_path: Path | str, task_id: str) -> str:
    """What `deltafuse evidence` tells the Worker after recording an already-green Red.

    "Return this outcome upstream" named no command (cls-g31g-m02b, 2026-10-04).
    """
    change_dir = Path(change_path)
    try:
        # Found as every other Core step finds it: `TASK-NNN-<slug>.md` is allowed.
        task_file, _ = _artifact_file(change_dir / "tasks", task_id, "task")
        meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    except Exception:  # an unreadable task file only loses the specific advice
        meta = {}
    if not supersede_errors(change_dir, task_id, meta if isinstance(meta, dict) else {}):
        advice = (
            "The task changes no requirement, so earlier work already meets it: close it with "
            f"`deltafuse state {change_path} --task {task_id} --status superseded`; its test "
            "stays as regression."
        )
    else:
        advice = (
            "The task promises a requirement delta, so a passing oracle on unchanged code is "
            "for the human to settle: stop and report it."
        )
    return (
        "Red is already-green: the oracle passed on unchanged product code, so there is "
        f"nothing to implement against it. {advice} Do not proceed to Implement on this Red."
    )
SLICE_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"specified"},
}
# A task status belongs to a phase of its Change: it may not run ahead of the
# gates the Change has passed. Task target status -> (Change statuses that own
# that phase, the gate that opens the next one). q0 run 20260921T081038Z: both
# tasks reached 'implemented' while the Change sat at 'decomposed', and the
# queue, reading task statuses, sent the Worker to verify.
TASK_PHASE_CHANGE_STATUSES: dict[str, tuple[set[str], str]] = {
    "declaring": ({"decomposed", "declaring"}, "decomposed"),
    "declared": ({"decomposed", "declaring"}, "decomposed"),
    "implementing": ({"declared", "implementing"}, "declaring"),
    "implemented": ({"declared", "implementing"}, "declaring"),
    "verified": ({"implemented", "verifying"}, "implemented"),
}

# Every forward Change status in order, in-flight ones between their neighbours.
_FORWARD_STATUSES = (
    "normalized",
    "analyzing",
    "analyzed",
    "specification-proposed",
    "specified",
    "decomposed",
    "declaring",
    "declared",
    "implementing",
    "implemented",
    "verifying",
    "converged",
)


def gate_order_errors(change_path: Path | str, gate: str) -> list[str]:
    """Whether `gate` is the Change's turn, or one it already passed.

    check_gate proves a gate's content, not its turn; advance enforces the
    turn. In q0 run 20260921T081038Z the Worker ran `check-gate implemented` on
    a Change still at 'decomposed', read "passed", and advance refused it a
    second later. Statuses outside the forward chain are left to their own
    contracts.
    """
    gate = (gate or "").strip().lower()
    if gate not in GATE_TARGETS:
        return []
    try:
        current = _load_change_yaml(Path(change_path)).get("status")
    except TransitionError:
        return []
    if current in GATE_ALLOWED_FROM[gate]:
        return []
    order = _FORWARD_STATUSES
    if str(current) not in order or order.index(str(current)) >= order.index(GATE_TARGETS[gate]):
        return []  # not a forward status, or the gate is already passed
    return [
        f"Gate {gate}: not this Change's turn - status is '{current}', and this gate "
        f"applies from {sorted(GATE_ALLOWED_FROM[gate])}"
    ]
def set_change_intent(start: Path | str, intent: str) -> dict[str, Any]:
    """Core-owned write of change.yaml `intent`, open only until Intake closes (FL-1).

    The Artifact Writer no longer takes `intent`: a feature relabelled `bugfix` after Analyze
    skipped the specification Human Gate. Intake classifies the request; the `intake` gate
    records the answer in its receipt and every later gate reads it from there.
    """
    from deltafuse.core.schemas import SchemaRegistry

    change_path, product_root = _change_dir(start)
    allowed = (SchemaRegistry().get_schema("change").get("properties") or {}).get("intent", {}).get("enum") or []
    if intent not in allowed:
        raise TransitionError(f"intent must be one of {', '.join(map(str, allowed))}; got {intent!r}")
    with ProductMutationLock(product_root):
        data = _load_change_yaml(change_path)
        current = data.get("intent")
        if data.get("status") != INITIAL_STATUS or intake_facts(change_path):
            raise TransitionError(
                f"intent is fixed when Intake closes (it is {current!r}, the Change is "
                f"'{data.get('status')}'): the gates read it from the intake receipt. A Change opened "
                "under the wrong intent is closed by the human (`deltafuse decide <change-dir> --close "
                "--status rejected --note \"<why>\"`) and opened again"
            )
        if current == intent:
            return {"ok": True, "artifact": "change", "field": "intent", "from": current, "to": intent,
                    "receipt": None, "unchanged": True}
        data["intent"] = intent
        new = yaml.safe_dump(data, sort_keys=False, allow_unicode=True).encode("utf-8")
        entry = receipts.append(
            change_path,
            change=str(data.get("id") or change_path.name),
            kind="state",
            act={"artifact": "change", "field": "intent", "from": current, "to": intent},
            paths={_rel(product_root, change_path / "change.yaml"): receipts.content_digest(new)},
        )
        atomic_write(change_path / "change.yaml", new)
    return {"ok": True, "artifact": "change", "field": "intent", "from": current, "to": intent,
            "receipt": entry["digest"]}


# Change-level in-flight statuses the Worker may request through the Core.
CHANGE_INFLIGHT_STATUSES = {"specification-proposed"}


def set_artifact_status(
    start: Path | str,
    *,
    status: str,
    task_id: str | None = None,
    slice_id: str | None = None,
    change_status: bool = False,
    human: bool = False,
    record: bool = True,
) -> dict[str, Any]:
    """Core-owned write of one artifact status (V3-FIX-010).

    Exactly one of task_id / slice_id / change_status selects the artifact.
    The transition must be allowed, the Change receipt chain must be intact,
    and the write is journaled like every other Core status write. `human` is set
    only by `deltafuse decide`, after the Human Gate check: it alone may cancel a task.
    ``record=False`` (only `decide`, for a task) writes the status and leaves the record to the
    caller, whose one `decide` record names the file (`path`, `digest` in the result).
    """
    if sum(bool(x) for x in (task_id, slice_id, change_status)) != 1:
        raise TransitionError("choose exactly one of --task, --slice, or --change")
    change_path, product_root = _change_dir(start)

    with ProductMutationLock(product_root):
        chain_errors = receipt_chain_errors(product_root, change_path)
        if chain_errors:
            raise TransitionError(f"transition chain invalid: {'; '.join(chain_errors)}")

        if task_id:
            file, task_id = _artifact_file(change_path / "tasks", task_id, "task")
        elif slice_id:
            file, slice_id = _artifact_file(change_path / "slices", slice_id, "slice")
        data = _load_change_yaml(change_path)
        change_id = data.get("id") or change_path.name

        if change_status:
            current = data.get("status")
            if status not in CHANGE_INFLIGHT_STATUSES:
                raise TransitionError(
                    f"Change status '{status}' is Core-gated; use deltafuse advance"
                )
            # The table maps from -> to. Reading it backwards let a Change
            # go back to `specification-proposed` from `specified`, reopening
            # a Human Gate the human had already answered (found 2026-09-23).
            if status not in ALLOWED_CHANGE_TRANSITIONS.get(str(current), set()):
                raise TransitionError(
                    f"cannot set Change status '{status}' from '{current}'"
                )
            # The only status left here is `specification-proposed`.
            # Proposing hands the spec to the Human Gate. A spec delta that
            # fails the machine checks is the Worker's to fix: letting it
            # through put a format error in front of the human, who can
            # neither accept it (the gate still fails) nor fix it, and the
            # run died on specify. Everything the Worker can fix must pass
            # first; the errors go back to the Worker. `human=False` also
            # leaves out a capability still in `draft`, which is the human's
            # to accept together with the specification - requiring it here
            # deadlocked specify, because `decide --spec` needs this status.
            gate_errors = check_gate(change_path, "specified", assume_status=status, human=False)
            if gate_errors:
                raise TransitionError(
                    "spec delta is not ready for the Human Gate; fix and propose again: "
                    + "; ".join(gate_errors)
                )
            record = record_status_move(
                change_path, kind="state", status=status, act={"artifact": "change"}, data=data, with_tree=False
            )
            return {"ok": True, "artifact": "change", "from": current, "to": status, "receipt": record["digest"]}
        else:
            allowed = TASK_STATUS_TRANSITIONS if task_id else SLICE_STATUS_TRANSITIONS
            meta, body = parse_frontmatter(file.read_text(encoding="utf-8"))
            current = meta.get("status")
            if current == status:
                # Asking again for the status it already has is not an error:
                # q0 run M03 20260921T215701Z re-sent `verified` and was refused.
                # Nothing is written and no receipt is added.
                return {
                    "ok": True,
                    "artifact": "task" if task_id else "slice",
                    "from": current,
                    "to": status,
                    "receipt": None,
                    "unchanged": True,
                }
            if task_id and current == "blocked" and not human:
                raise TransitionError(human_unblock_hint(change_path, task_id))
            if task_id and status in HUMAN_TASK_STATUSES and not human:
                raise TransitionError(human_cancel_hint(change_path, task_id))
            if current not in allowed or status not in allowed[current]:
                raise TransitionError(
                    f"cannot set status '{status}' from '{current}' for {file.name}"
                )
            if task_id and status == "superseded":
                refusals = supersede_errors(change_path, task_id, meta)
                if refusals:
                    raise TransitionError("; ".join(refusals))
            if task_id and status == "blocked":
                # Gemma 31B shakedown cls-g31-m03 (2026-10-06): the Worker rewrote a frozen
                # test, Green was refused for it, and the task was then marked blocked as an
                # "oracle mismatch" - the halt read to the human as a declared oracle no code
                # can pass. Blocked is judged on the oracle as declared.
                red_file = change_path / "evidence" / "red" / f"{task_id}.yaml"
                if red_file.is_file():
                    changed = frozen_oracle_errors(red_file, product_root, f"Red of {task_id}")
                    if changed:
                        raise TransitionError(
                            f"task {task_id} cannot be marked blocked while its declared oracle is "
                            f"changed ({'; '.join(changed)}): restore the tests as Red froze them, "
                            "then block only if that declared oracle itself is wrong"
                        )
                if not human:
                    no_attempt = green_attempt_error(change_path, product_root, task_id)
                    if no_attempt:
                        raise TransitionError(no_attempt)
            if task_id and status in TASK_PHASE_CHANGE_STATUSES:
                owners, gate = TASK_PHASE_CHANGE_STATUSES[status]
                change_status_now = data.get("status")
                if (
                    status in REOPENED_DECLARE_STATUSES
                    and change_status_now in REOPENED_CHANGE_STATUSES
                    and task_reopened(change_path, task_id)
                ):
                    # The human reopened this task after its oracle proved wrong
                    # (ref-m01-352): it is declared again while its siblings implement.
                    owners = owners | REOPENED_CHANGE_STATUSES
                if change_status_now not in owners:
                    raise TransitionError(
                        f"task {task_id} cannot become '{status}' while the Change is "
                        f"'{change_status_now}': a task may not run ahead of its Change "
                        f"(needs the Change in {sorted(owners)}; pass the '{gate}' gate "
                        f"first with deltafuse advance)"
                    )
            if task_id and status == "declared":
                # A-13, O5: declared means the task holds the Red the declaring gate accepts.
                refusals = declared_red_errors(change_path, task_id, product_root)
                if refusals:
                    raise TransitionError("; ".join(refusals))
            meta["status"] = status
            new = f"---\n{yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)}---\n{body}".encode("utf-8")
            atomic_write(file, new)

        artifact = "task" if task_id else "slice"
        if not record:
            return {"ok": True, "artifact": artifact, "from": current, "to": status, "receipt": None,
                    "path": _rel(product_root, file), "digest": receipts.content_digest(new)}
        # The record names the file it rewrote (TASK-NNN-<slug>.md may hold TASK-NNN) and the
        # bytes it wrote: the leash vouches for a structural artifact by them (roadmap item 1).
        entry = receipts.append(
            change_path,
            change=str(change_id),
            kind="state",
            act={"artifact": artifact, "id": task_id or slice_id, "from": current, "to": status},
            paths={_rel(product_root, file): receipts.content_digest(new)},
        )
        return {"ok": True, "artifact": artifact, "from": current, "to": status, "receipt": entry["digest"]}
