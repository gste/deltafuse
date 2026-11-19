"""What the Worker protocol (core/protocol.py) and the leash share about the active Changes: the
product root, the Changes' home, the intake sources still waiting, the installed skills, and the
step a Change is on as the leash reads it (`WorkItem`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.config import config_section
from deltafuse.core.frontmatter import iter_frontmatter
from deltafuse.core.fsm import find_repo_root
from deltafuse.core.context import posix_relpath
from deltafuse.core.steps import STEP_CONTRACTS


class QueueError(Exception):
    """Product root / lock missing or unreadable."""


@dataclass
class WorkItem:
    kind: str
    step: str | None
    skill: str | None
    gate: str | None
    change_id: str | None
    path: str | None
    task: str | None
    task_path: str | None
    reason: str
    analyze_pass: str | None = None
    specify_pass: str | None = None
    capability: str | None = None
    slice_id: str | None = None
    spec_refs: list[str] = field(default_factory=list)
    allowed_read: list[str] = field(default_factory=list)
    allowed_write: list[str] = field(default_factory=list)
    halt_kind: str | None = None
    intake_pending: bool | None = None
    # Where this step's skill is installed. Named, not guessed: a Worker that
    # had only the skill's name read `docs/skills` and counted a hallucinated
    # path against itself (M01 on gemma-4-26b-a4b, 2026-09-22).
    skill_path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WorkQueue:
    ready: list[WorkItem] = field(default_factory=list)
    blocked: list[WorkItem] = field(default_factory=list)


def _rel(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _task_sort_key(task_id: str) -> tuple[int, str]:
    digits = "".join(c for c in task_id.split("-", 1)[-1] if c.isdigit())
    return (int(digits) if digits else 0, task_id)


def _item_for_step(
    step: str,
    *,
    change_id: str | None,
    path: str | None,
    reason: str,
    task: str | None = None,
    task_path: str | None = None,
    kind: str = "ready",
    analyze_pass: str | None = None,
    specify_pass: str | None = None,
    capability: str | None = None,
    slice_id: str | None = None,
    spec_refs: list[str] | None = None,
    allowed_read: list[str] | None = None,
    allowed_write: list[str] | None = None,
    halt_kind: str | None = None,
    intake_pending: bool | None = None,
) -> WorkItem:
    spec = STEP_CONTRACTS[step]
    return WorkItem(
        kind=kind,
        step=step,
        skill=spec["skill"],
        gate=spec["gate"],
        change_id=change_id,
        path=path,
        task=task,
        task_path=task_path,
        reason=reason,
        analyze_pass=analyze_pass,
        specify_pass=specify_pass,
        capability=capability,
        slice_id=slice_id,
        spec_refs=list(spec_refs or []),
        allowed_read=list(allowed_read or []),
        allowed_write=list(allowed_write or []),
        halt_kind=halt_kind,
        intake_pending=intake_pending,
    )


def load_product_root(start: Path | str) -> Path:
    path = Path(start).resolve()
    if path.is_file():
        path = path.parent
    if (path / "change.yaml").is_file():
        root = find_repo_root(path)
    else:
        root = path if (path / ".deltafuse").is_dir() else find_repo_root(path)
    lock = root / ".deltafuse" / "lock.yaml"
    if not lock.is_file():
        raise QueueError(f"Not a DeltaFuse product (missing {lock.as_posix()})")
    return root


def changes_dir(product_root: Path) -> Path:
    rel = config_section(product_root, "paths").get("changes")
    return product_root / (rel if isinstance(rel, str) else "docs/changes")


def _consumed_intake_refs(product_root: Path) -> set[str]:
    """Intake sources some Change - active or archived - already took in."""
    roots = [changes_dir(product_root), product_root / "docs" / "archive" / "changes"]
    consumed: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for change_file in root.glob("*/change.yaml"):
            try:
                data = yaml.safe_load(change_file.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            source = data.get("source") if isinstance(data, dict) else None
            refs = source.get("intake_refs") if isinstance(source, dict) else None
            for ref in refs or []:
                if isinstance(ref, str):
                    consumed.add(posix_relpath(ref))
    return consumed


def intake_sources_pending(product_root: Path) -> bool:
    """True when docs/intake has a source no Change has taken in yet.

    README / .gitkeep never count, and neither does a source named in some
    Change's `source.intake_refs`, archived ones included. q0 run M03
    20260921T215701Z: after CHG-001 converged and was archived, its intake
    note still counted as pending, and the Worker opened CHG-002 from the same
    request - a loop only the budget would have stopped.
    """
    intake = product_root / "docs" / "intake"
    if not intake.is_dir():
        return False
    from deltafuse.core.product_layout import FUSEBACK_REPORTS

    skip = {"readme.md", ".gitkeep"}
    consumed = _consumed_intake_refs(product_root)
    for path in intake.iterdir():
        if path.name.lower() in skip:
            continue
        if path.relative_to(product_root).as_posix() == FUSEBACK_REPORTS:
            continue  # Fuseback's working reports, not a source to take in (A-7)
        rel = path.relative_to(product_root).as_posix()
        if rel in consumed or any(ref.startswith(rel + "/") for ref in consumed):
            continue
        if path.is_file() or path.is_dir():
            return True
    return False


def _load_tasks(change_path: Path) -> list[tuple[str, str, Path, dict[str, Any]]]:
    """(id, status, file, frontmatter) of each readable task, in task-number order."""
    found = [
        (meta["id"], meta["status"], task_file, meta)
        for task_file, meta in iter_frontmatter(change_path / "tasks")
        if isinstance(meta.get("id"), str) and isinstance(meta.get("status"), str)
    ]
    found.sort(key=lambda row: _task_sort_key(row[0]))
    return found


def slices_without_tasks(change_path: Path) -> list[str]:
    """Slice ids no task (other than a cancelled one) belongs to - what a `tasks-missing` gap
    pass leaves for Decompose (df-gates #5)."""
    slice_ids = [
        meta["id"] for _, meta in iter_frontmatter(Path(change_path) / "slices") if isinstance(meta.get("id"), str)
    ]
    covered = {
        meta.get("slice") for _, _, _, meta in _load_tasks(Path(change_path)) if meta.get("status") != "cancelled"
    }
    return [sid for sid in slice_ids if sid not in covered]


DEFAULT_ADAPTER_ROOTS = (".agents/skills", ".cursor/skills", ".gemini/skills")


def adapter_skill_roots(product_root: Path) -> list[str]:
    """Where installed skills live, from `adapters.roots` in the product config."""
    roots = config_section(product_root, "adapters", tolerate=(OSError, yaml.YAMLError)).get("roots")
    if isinstance(roots, list) and roots:
        return [str(r) for r in roots if isinstance(r, str) and r.strip()]
    return list(DEFAULT_ADAPTER_ROOTS)


def skill_file(product_root: Path, skill: str | None) -> str | None:
    """Installed `SKILL.md` of a step, relative to the product root."""
    if not skill:
        return None
    for root in adapter_skill_roots(product_root):
        candidate = product_root / root / skill / "SKILL.md"
        if candidate.is_file():
            return candidate.relative_to(product_root).as_posix()
    return None


def _name_skill_files(queue: "WorkQueue", product_root: Path) -> None:
    cache: dict[str, str | None] = {}
    for item in [*queue.ready, *queue.blocked]:
        if item.skill and item.skill not in cache:
            cache[item.skill] = skill_file(product_root, item.skill)
        if item.skill:
            item.skill_path = cache[item.skill]


def build_work_queue(
    start: Path | str,
    *,
    only_change: Path | None = None,
) -> WorkQueue:
    """Every active Change's step as `next` reads it from the gate table (core/protocol.py): the
    Worker's in `ready`, the human's in `blocked`."""
    from deltafuse.core.protocol import pick, selections

    product_root = load_product_root(start)
    queue = WorkQueue()
    found = selections(product_root, Path(only_change).resolve() if only_change is not None else None)
    first = pick(found)
    for sel in sorted(found, key=lambda s: (s is not first, s.ctx.change_id)):
        item = sel.item()
        (queue.ready if item.kind == "ready" else queue.blocked).append(item)
    if not found:
        queue.ready.append(
            _item_for_step(
                "intake", change_id=None, path=None, reason="No active Change; start /intake",
                intake_pending=intake_sources_pending(product_root),
            )
        )
    _name_skill_files(queue, product_root)
    return queue


def select_next(queue: WorkQueue) -> WorkItem | None:
    return queue.ready[0] if queue.ready else None


def _choice(choice_id: str, label: str, command: str | None) -> dict[str, Any]:
    return {"id": choice_id, "label": label, "command": command}


def _human_gate_halt(
    kind: str, prompt: str, choices: list[dict[str, Any]], product_root: Path
) -> dict[str, Any]:
    """A Human Gate halt that says how the human answers it.

    Without a Human Gate password a click in the chat runs `decide`, so the halt
    is buttons. With one, `decide` reads the password only from an interactive
    terminal and refuses anything else (core/gate_password.py): a button would
    fail, so the halt says the human types the command in a terminal, marks the
    choices, and puts the commands in the prompt to copy. Optional properties of
    contract v1: a host that ignores them still runs `command` as-is and gets
    `decide`'s own refusal, which names the same thing.
    """
    from deltafuse.core import gate_password

    halt: dict[str, Any] = {"kind": kind, "prompt": prompt, "choices": choices}
    if not gate_password.is_enabled(product_root):
        halt["human_check"] = "none"
        halt["prompt"] = f"{prompt} Show them as buttons in the chat; a click runs the command."
        return halt
    runnable = [row for row in choices if row["command"]]
    for row in runnable:
        row["interactive_only"] = True
    halt["human_check"] = "password"
    halt["terminal_required"] = True
    commands = "\n".join(f"  {row['label']}: {row['command']}" for row in runnable)
    halt["prompt"] = (
        f"{prompt} This product guards the Human Gate with a password, so a button cannot answer it. "
        "Do not run these commands and do not pick one: tell the human to open a terminal at the "
        "product root, run the command of their choice and type the password there.\n" + commands
    )
    return halt


def product_warnings(product_root: Path | None) -> list[str]:
    """What the human should know about the product although no step is refused for it (FW-13).

    Today one thing: the leash is on and no pre-commit hook runs it in this clone - hooks are not
    cloned, and `core.hooksPath` set after `init` moves git away from the installed one - so
    commits go unjudged. `next` is the command run at every step; `leash` and `validate-layout`
    say the same. Silent in CI (`CI` set): a checkout there has no hook and the leash job judges.
    """
    import os

    if product_root is None:
        return []
    found: list[str] = []
    if os.environ.get("CI"):
        return found
    from deltafuse.core.leash import hook_warning

    try:
        warning = hook_warning(product_root)
    except OSError:  # an unreadable hook is not a reason to fail `next`
        return found
    return found + ([warning] if warning is not None else [])
