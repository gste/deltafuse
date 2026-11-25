"""What the Core still records about a Change besides its gates (3.4 П9).

Until 3.3 this module held the lifecycle's transition table, `deltafuse advance` and
`deltafuse state`: a Change, a task and a slice each had a status, and every move of one was a
command. 3.4 П9 removes them: the gate table (core/gates.py) and the Change's journal hold the
state, `deltafuse done` and `deltafuse decide` (core/protocol.py, core/decide.py) record it. What
is left here: the `decide` record, the task file lookup, and the rules about a task's oracle that
`deltafuse issue` and `deltafuse evidence` share.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.artifact_storage import atomic_write
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.fsm import find_repo_root
from deltafuse.core import receipts


class TransitionError(Exception):
    """A record of the Core could not be written, or a task file could not be found."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = list(errors) if errors else [message]


def _artifact_file(folder: Path, artifact_id: str, kind: str) -> tuple[Path, str]:
    """The task or slice file for `artifact_id`, and its canonical id.

    The decompose skill allows `TASK-NNN-<slug>.md` with frontmatter id `TASK-NNN`, and
    `deltafuse next` names tasks by that id (q0 run 20260921T111852Z).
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


def change_id_of(change_path: Path | str) -> str:
    """The Change's id as change.yaml names it, else its directory name."""
    try:
        data = yaml.safe_load((Path(change_path) / "change.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        data = None
    cid = data.get("id") if isinstance(data, dict) else None
    return str(cid or Path(change_path).name)


def change_records(change_path: Path | str) -> list[dict[str, Any]]:
    """The Core's records of one Change, oldest first: its own journal (core/receipts.py)."""
    return receipts.records(change_path)


def record_decide(
    change_path: Path | str,
    *,
    act: dict[str, Any],
    paths: dict[str, str] | None = None,
    human_check: str = "none",
    who: str | None = None,
) -> dict[str, Any]:
    """One `decide` record for one act of the human: every file it wrote, moved, restored or
    removed in `paths`. The caller holds the product mutation lock."""
    tree = None
    if act.get("void_from"):
        # A verdict that voids gates is where the next step begins (3.4 П2, section 6.1): the phases
        # judge from its manifest, as from a gate's.
        from deltafuse.core import manifest
        from deltafuse.core.fsm import find_repo_root

        tree = manifest.record_tree(find_repo_root(Path(change_path)), change_path)
    return receipts.append(
        change_path, change=change_id_of(change_path), kind="decide", act=act, paths=paths, by="human",
        human_check=human_check, tree=tree, who=who,
    )


def verdict_stands(
    change_path: Path | str,
    *,
    rel: str,
    subject: str,
    decision: str,
    artifact: Path | None = None,
) -> bool:
    """The human's latest verdict on this file of the Change is this one, and the file is still what
    the verdict wrote (the latest `decide` record of the Change's journal naming the path)."""
    return receipts.verdict_stands(
        receipts.records(change_path), rel=rel, subject=subject, decision=decision, artifact=artifact,
    )


def latest_gate(change_path: Path | str, gate: str) -> dict[str, Any] | None:
    """The `gate` record of `gate` the Change's records hold now (folded), or None."""
    from deltafuse.core.gates import fold

    return fold(change_path).held.get(gate)


def task_verdict(change_path: Path | str, task: str) -> str | None:
    """The human's latest decision on this task of the Change (`cancelled`, `returned`), or None."""
    return receipts.task_verdict(change_path, task)


def task_reopened(change_path: Path | str, task: str) -> bool:
    return task_verdict(change_path, task) == "returned"


# Closes the human records with `deltafuse decide <change-dir> --close --status <status> --note ...`.
CLOSE_STATUSES = frozenset({"rejected", "duplicate", "superseded", "not-reproduced"})
CLOSE_VERDICT = "change"  # the subject of a close (3.4 П5)


def _record_trace_warnings(change_path: Path) -> None:
    """P12 (workflow.trace_claims: warn, default off): the Core writes its own advisory findings
    when it records `converged` - a warning printed to stderr and never written anywhere is one the
    Verify skill can silently walk past. Written (even as an empty list) every time while `warn` is
    set, so a claim fixed since the last pass does not leave a stale finding; not written when off."""
    from deltafuse.core.analyze import claim_trace_warnings
    from deltafuse.core.config import load_trace_claims_mode

    if load_trace_claims_mode(find_repo_root(change_path)) != "warn":
        return
    warnings = claim_trace_warnings(change_path)
    atomic_write(
        change_path / "evidence" / "verification" / "trace_warnings.yaml",
        yaml.safe_dump({"warnings": warnings}, sort_keys=False, allow_unicode=True).encode("utf-8"),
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
    """Why the Worker may not raise an issue on this task in Implement yet: no Green was tried against its Red.

    ref-v338-a-M01 (2026-10-20): the reference, reading the history of a reopened task, blocked it
    "as a probe" before writing any code, and the run halted for the human with an oracle nobody had
    tried. An issue on the task says the declared oracle proved wrong; what proves it is a Green the Core
    recorded against that oracle, and the human reads it (3.4 П5: `deltafuse issue`, before it `done --blocked`).
    """
    where = Path(change_path).as_posix()
    retry = (
        f"implement the product change and record Green with `deltafuse evidence {where} --phase green "
        f"--task {task_id}`; raise the issue only if that run shows the declared oracle itself "
        "is wrong - the Core keeps the failed Green record for the human"
    )
    red = _evidence_record(change_path, "red", task_id)
    if red is None:
        return (
            f"no issue is raised on task {task_id} in Implement: it has no Red record, so there is no declared oracle to "
            f"be wrong. Declare it first; then {retry}"
        )
    green = _evidence_record(change_path, "green", task_id)
    if green is not None:
        from deltafuse.core.evidence import evidence_stamp_error

        if evidence_stamp_error(green, Path(product_root)) is None and str(green.get("timestamp") or "") >= str(
            red.get("timestamp") or ""
        ):
            return None
    return f"no issue is raised on task {task_id} before a Green attempt against the oracle Red froze: {retry}"


def red_result(change_path: Path, task_id: str) -> str | None:
    """The `result` of a task's Red record, or None when it has none."""
    result = (_evidence_record(change_path, "red", task_id) or {}).get("result")
    return str(result) if result else None


def already_green_advice(change_path: Path | str, task_id: str) -> str:
    """What `deltafuse evidence` tells the Worker after recording an already-green Red.

    "Return this outcome upstream" named no command (cls-g31g-m02b, 2026-10-04). 3.4 П9: a task that
    changes no requirement is superseded by that fact - nothing is set; one that promises a delta is
    the human's contradiction (`declared.contradiction`).
    """
    change_dir = Path(change_path)
    try:
        task_file, _ = _artifact_file(change_dir / "tasks", task_id, "task")
        meta, _ = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    except Exception:  # an unreadable task file only loses the specific advice
        meta = {}
    delta = str((meta if isinstance(meta, dict) else {}).get("requirement_delta") or "").strip().lower()
    if delta == "none":
        advice = (
            "The task changes no requirement, so earlier work already meets it: it is superseded by that "
            "fact and its test stays as regression. Go on with `deltafuse done <change-dir>`."
        )
    else:
        advice = (
            "The task promises a requirement delta, so a passing oracle on unchanged code is for the "
            "human to settle: `deltafuse next` halts for them. Stop and report it."
        )
    return (
        "Red is already-green: the oracle passed on unchanged product code, so there is "
        f"nothing to implement against it. {advice} Do not proceed to Implement on this Red."
    )
