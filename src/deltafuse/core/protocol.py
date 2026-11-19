"""The Worker protocol: `deltafuse next` and `deltafuse done` (3.4 П9).

`next` reads every active Change through the gate table (core/gates.py) and hands out one
requirement: the first that does not hold, a Worker's before a human's. Its answer carries the
instruction and the commands (`do`) - the last of every Worker's `do` is `deltafuse done <d>`.

`done <d>` writes what now holds: the step's bit when its requirement is the first unmet one, then,
while every requirement of the current gate holds, the Core's own requirements and the `gate` record
of each gate in turn. It never takes a gate name, a status or a unit.

    next  ->  do the instruction  ->  done  ->  (its answer is `next`'s for that Change)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deltafuse.core import gates, receipts

SCHEMA_VERSION = 2

# Exit codes of `next` and `done`.
EXIT_WORK = 0
EXIT_HALT = 1
EXIT_UNREADABLE = 2


class ProtocolError(Exception):
    """The product or the Change cannot be read: `next` and `done` exit 2."""


@dataclass
class Selection:
    """One Change as `next` answers for it."""

    ctx: gates.Ctx
    answer: gates.Answer | None
    closing: bool = False  # converged or closed and not yet in the archive

    @property
    def gate(self) -> str | None:
        if self.answer is not None and self.answer.requirement.gate is not None:
            return self.answer.requirement.gate
        return self.ctx.state.current

    @property
    def step(self) -> str | None:
        return gates.GATE_STEP.get(self.gate) if self.gate else None

    @property
    def owner(self) -> str:
        if self.answer is None:
            return "worker"
        return "human" if self.answer.outcome.state == "human" else "worker"

    @property
    def outcome(self) -> gates.Outcome | None:
        return self.answer.outcome if self.answer is not None else None

    @property
    def unit(self) -> str | None:
        return self.outcome.unit if self.outcome is not None else None

    @property
    def task(self) -> str | None:
        if self.answer is not None and self.answer.requirement.unit == "task":
            return self.unit
        return None

    def instruction(self) -> str:
        if self.closing:
            return (f"{self.ctx.change_id} is closed but still in {self.ctx.rel}: `deltafuse done {self.ctx.rel}` "
                    "moves it to the archive")
        if self.outcome is not None:
            return self.outcome.instruction
        return (f"Every requirement of the gate '{self.gate}' holds: `deltafuse done {self.ctx.rel}` records it")

    def do(self) -> list[str]:
        if self.owner == "human":
            return []
        if self.outcome is not None and self.outcome.do:
            return list(self.outcome.do)
        return [f"deltafuse done {self.ctx.rel}"]

    def item(self) -> Any:
        """The leash's view of this step (a write envelope's input)."""
        from deltafuse.core.queue import WorkItem
        from deltafuse.core.steps import STEP_CONTRACTS

        step = self.step
        spec = STEP_CONTRACTS.get(step or "", {})
        outcome = self.outcome
        task, task_path = self.task, outcome.task_path if outcome is not None else None
        allowed_write = list(outcome.write or []) if outcome is not None else []
        if self.answer is not None and self.answer.requirement.gate is None:
            # A prefix requirement (the package's own errors) is fixed with the Artifact Writer: it
            # opens the Change's own files, never the product a step would write.
            allowed_write = list(CHANGE_FILES)
        elif step in ("declare", "implement") and task is None and not self.closing:
            # A requirement of the whole gate (its paths, the specification): the task the step is
            # on bounds what may be written - the first one not yet through it, else the last.
            task = _task_on(self.ctx, step)
            task_path = self.ctx.task_rel(task) if task else None
        return WorkItem(
            kind="ready" if self.owner == "worker" else "blocked",
            step=step,
            skill=spec.get("skill"),
            gate=self.gate,
            change_id=self.ctx.change_id,
            path=self.ctx.rel,
            task=task,
            task_path=task_path,
            reason=self.instruction(),
            allowed_read=list(outcome.read or []) if outcome is not None else [],
            allowed_write=allowed_write,
            halt_kind=outcome.halt if outcome is not None else None,
            analyze_pass=_PASSES.get(self.answer.id) if self.answer is not None and step == "analyze" else None,
            specify_pass=_PASSES.get(self.answer.id) if self.answer is not None and step == "specify" else None,
            capability=self.unit if self.answer is not None and self.answer.id == "analyzed.slices" else None,
            slice_id=self.unit if self.answer is not None and self.answer.id == "specified.slice" else None,
        )


# What a fix of the package's own files writes: the Change's artifacts, through the Writer.
CHANGE_FILES = (
    "docs/changes/*/request.md",
    "docs/changes/*/change.yaml",
    "docs/changes/*/routing.yaml",
    "docs/changes/*/slices/**",
    "docs/changes/*/spec-delta.md",
    "docs/changes/*/tasks/**",
)


def _task_on(ctx: gates.Ctx, step: str) -> str | None:
    live = [t for t in ctx.tasks if ctx.task_state(t) not in ("cancelled", "superseded")]
    behind = ("pending",) if step == "declare" else ("pending", "declared")
    return next((t for t in live if ctx.task_state(t) in behind), live[-1] if live else None)


# The Analyze and Specify passes the leash and the tests name (until the WorkItem goes, step 6).
_PASSES = {"analyzed.routing": "routing", "analyzed.gap": "gap", "analyzed.slices": "slice",
           "specified.slice": "slice"}


def change_dirs(product_root: Path) -> list[Path]:
    """The active Changes: every package under `paths.changes` with a change.yaml."""
    from deltafuse.core.queue import changes_dir

    root = changes_dir(product_root)
    if not root.is_dir():
        return []
    return sorted(p.parent for p in root.glob("*/change.yaml"))


def select_change(change_dir: Path) -> Selection:
    ctx = gates.Ctx(change_dir)
    state = ctx.state
    if not state.chain_errors and (state.archived is not None or state.closed is not None):
        return Selection(ctx, None, closing=True)
    answer = gates.first_unmet(ctx)
    if answer is None and state.current is None:
        return Selection(ctx, None, closing=True)
    return Selection(ctx, answer)


def selections(product_root: Path, only: Path | None = None) -> list[Selection]:
    dirs = [Path(only).resolve()] if only is not None else change_dirs(product_root)
    return [select_change(d) for d in dirs]


def pick(found: list[Selection]) -> Selection | None:
    """A Worker's requirement before a human's; Changes by id."""
    ordered = sorted(found, key=lambda s: s.ctx.change_id)
    for want_closing in (False, True):
        for sel in ordered:
            if sel.owner == "worker" and sel.closing == want_closing:
                return sel
    return ordered[0] if ordered else None


# --- the answer ---------------------------------------------------------------------------------


def _choice(choice_id: str, label: str, command: str | None) -> dict[str, Any]:
    return {"id": choice_id, "label": label, "command": command}


_PROMPTS = {
    "decision": "A Decision is a Human Gate. Present these choices and wait. Do not pick.",
    "spec": "Specification accept is a Human Gate. Present these choices and wait. Do not pick.",
    "blocked": "Work is blocked and only the human answers it. Present the reason and these choices, and wait. "
    "Do not pick, do not auto-accept Decisions or merge.",
}


def build_halt(sel: Selection, product_root: Path) -> dict[str, Any]:
    """The halt of contract v1 for a human's requirement."""
    from deltafuse.core.queue import _human_gate_halt

    outcome = sel.outcome
    assert outcome is not None
    kind = outcome.halt or "blocked"
    choices = [_choice(cid, label, command) for cid, label, command in outcome.choices]
    choices.append(_choice("inspect", "Stop and inspect", None))
    reason = outcome.instruction + (": " + "; ".join(outcome.errors) if outcome.errors and kind == "blocked"
                                    and outcome.errors[0] not in outcome.instruction else "")
    prompt = f"{_PROMPTS.get(kind, _PROMPTS['blocked'])} {reason}".strip()
    if kind in ("decision", "spec") or any(c["command"] for c in choices):
        return _human_gate_halt(kind, prompt, choices, product_root)
    return {"kind": kind, "prompt": prompt, "choices": choices}


def done_halt(*, pending: bool) -> dict[str, Any]:
    return {
        "kind": "done",
        "prompt": (
            "No Worker step is ready and no new intake file is waiting. "
            "Do not start a Change unless the human already stated one in this chat. "
            "Merge/push is a Human Gate. Do not git push."
        ),
        "choices": [_choice("inspect", "Stop", None)],
    }


def _envelope_lists(sel: Selection, product_root: Path) -> tuple[list[str], list[str]]:
    from deltafuse.core.leash import build_envelope

    if sel.owner != "worker" or sel.step is None:
        return [], []
    env = build_envelope(sel.item(), product_root) or {}
    return list(env.get("read") or []), list(env.get("write") or [])


def _waiting_row(sel: Selection) -> dict[str, Any]:
    return {
        "change": sel.ctx.change_id,
        "requirement": sel.answer.id if sel.answer is not None else None,
        "owner": sel.owner,
    }


def payload(product_root: Path, sel: Selection | None, others: list[Selection], *,
            intake_pending: bool | None = None) -> dict[str, Any]:
    """`next --json` (schema 2) for the selected Change."""
    from deltafuse.core.queue import product_warnings, skill_file
    from deltafuse.core.steps import STEP_CONTRACTS

    base: dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    if sel is None:
        if intake_pending:
            from deltafuse.core.leash import envelope_read_globs, envelope_write_globs
            from deltafuse.core.queue import _item_for_step

            item = _item_for_step("intake", change_id=None, path=None, reason="")
            return {
                **base, "change": None, "path": None, "gate": None, "step": "intake", "skill": "intake",
                "skill_path": skill_file(product_root, "intake"),
                "requirement": None,
                "instruction": "An intake source in docs/intake/ waits for a Change: open one for it "
                "(`deltafuse new <product-root> CHG-NNN --intent <intent>`) and normalize its request",
                "errors": [], "read": envelope_read_globs(item, product_root),
                "write": envelope_write_globs(item, product_root),
                "do": ["deltafuse new <product-root> <CHG-NNN> --intent <intent>"],
                "halt": None, "waiting": [_waiting_row(s) for s in others], "intake_pending": True,
                "warnings": product_warnings(product_root),
            }
        return {
            **base, "change": None, "path": None, "gate": None, "step": None, "skill": None, "skill_path": None,
            "requirement": None, "instruction": "", "errors": [], "read": [], "write": [], "do": [],
            "halt": done_halt(pending=False), "waiting": [_waiting_row(s) for s in others],
            "intake_pending": False, "warnings": product_warnings(product_root),
        }
    step = sel.step
    skill = STEP_CONTRACTS.get(step or "", {}).get("skill")
    outcome = sel.outcome
    read, write = _envelope_lists(sel, product_root)
    requirement = None
    if sel.answer is not None:
        requirement = {"id": sel.answer.id, "owner": sel.answer.owner, "unit": sel.unit}
    return {
        **base,
        "change": sel.ctx.change_id,
        "path": sel.ctx.rel,
        "gate": sel.gate,
        "step": step,
        "skill": skill,
        "skill_path": skill_file(product_root, skill) if skill else None,
        "requirement": requirement,
        "instruction": sel.instruction(),
        "errors": list(outcome.errors) if outcome is not None and outcome.state != "human" else [],
        "read": read,
        "write": write,
        "do": sel.do(),
        "halt": build_halt(sel, product_root) if sel.owner == "human" else None,
        "waiting": [_waiting_row(s) for s in others],
        "warnings": product_warnings(product_root),
    }


def product_refusal(product_root: Path) -> dict[str, Any] | None:
    """`open.legacy` and `open.pin` asked of the product itself: a product the Core may not move halts
    `next` whether or not a Change is active (FL-11, FW-10, П1's hard switch)."""
    from deltafuse.core.lock import product_pin_errors

    found = product_pin_errors(product_root)
    if not found:
        return None
    legacy = receipts.legacy_refusal(product_root)
    rid = "open.legacy" if legacy else "open.pin"
    prompt = f"{_PROMPTS['blocked']} The product's lock does not match: " + "; ".join(found)
    return {
        "schema_version": SCHEMA_VERSION, "change": None, "path": None, "gate": None, "step": None, "skill": None,
        "skill_path": None, "requirement": {"id": rid, "owner": "human", "unit": None},
        "instruction": "the product's lock does not match: " + "; ".join(found), "errors": list(found),
        "read": [], "write": [], "do": [],
        "halt": {"kind": "blocked", "prompt": prompt, "choices": [_choice("inspect", "Stop and inspect", None)]},
        "waiting": [], "warnings": [],
    }


def exit_code(data: dict[str, Any]) -> int:
    halt = data.get("halt")
    if halt is not None and halt.get("kind") != "done":
        return EXIT_HALT
    return EXIT_WORK


def next_payload(start: Path | str) -> tuple[dict[str, Any], Path]:
    """`deltafuse next [path]`: (the answer, the product root). Raises ProtocolError (exit 2)."""
    from deltafuse.core.queue import QueueError, intake_sources_pending, load_product_root

    target = Path(start).resolve()
    try:
        product_root = load_product_root(target)
    except QueueError as ex:
        raise ProtocolError(str(ex)) from ex
    only = target if (target / "change.yaml").is_file() else None
    refused = product_refusal(product_root)
    if refused is not None:
        return refused, product_root
    found = selections(product_root, only)
    sel = pick(found)
    others = [s for s in found if s is not sel]
    if sel is None:
        pending = only is None and intake_sources_pending(product_root)
        return payload(product_root, None, others, intake_pending=pending), product_root
    return payload(product_root, sel, others), product_root


# --- text --------------------------------------------------------------------------------------


def render_text(data: dict[str, Any]) -> str:
    """The one text form of a `next` (or `done`) answer: `--human` and the default print it."""
    lines: list[str] = []
    if data.get("change"):
        lines.append(f"change: {data['change']} ({data['path']})")
        lines.append(f"gate: {data.get('gate') or '-'}   step: {data.get('step') or '-'}")
        if data.get("skill"):
            lines.append(f"skill: /{data['skill']} ({data.get('skill_path') or 'not installed'})")
        req = data.get("requirement")
        if req:
            unit = f" unit {req['unit']}" if req.get("unit") else ""
            lines.append(f"requirement: {req['id']} ({req['owner']}){unit}")
    elif data.get("step") == "intake":
        lines.append("change: - (a new intake source waits)")
    if data.get("instruction"):
        lines.append(f"instruction: {data['instruction']}")
    for err in data.get("errors") or []:
        lines.append(f"error: {err}")
    for glob in data.get("read") or []:
        lines.append(f"read: {glob}")
    for glob in data.get("write") or []:
        lines.append(f"write: {glob}")
    for cmd in data.get("do") or []:
        lines.append(f"do: {cmd}")
    halt = data.get("halt")
    if halt:
        lines.append(f"halt: {halt.get('kind')}")
        lines.append(f"prompt: {halt.get('prompt')}")
        for choice in halt.get("choices") or []:
            cmd = choice.get("command")
            lines.append(f"choice: {choice.get('label')}" + (f": {cmd}" if cmd else ""))
    for row in data.get("recorded") or []:
        lines.append(f"recorded: {row}")
    for row in data.get("waiting") or []:
        lines.append(f"waiting: {row['change']} {row.get('requirement') or '-'} ({row['owner']})")
    return "\n".join(lines)


# --- explain -----------------------------------------------------------------------------------


def explain(change_dir: Path | str) -> dict[str, Any]:
    """Every gate of a Change with the answer of each requirement; read only."""
    ctx = gates.Ctx(change_dir)
    out: list[dict[str, Any]] = []
    for gate in gates.GATES:
        record = ctx.state.held.get(gate)
        rows = []
        for answer in gates.gate_answers(ctx, gate, prefix=gate == gates.GATES[0]):
            outcome = answer.outcome
            rows.append({
                "id": answer.id,
                "owner": answer.owner,
                "state": "ok" if outcome is None else outcome.state,
                "unit": outcome.unit if outcome is not None else None,
                "instruction": outcome.instruction if outcome is not None else "",
                "errors": list(outcome.errors) if outcome is not None else [],
            })
        out.append({
            "gate": gate,
            "recorded": record is not None,
            "seq": record.get("seq") if record is not None else None,
            "current": gate == ctx.state.current,
            "requirements": rows,
        })
    return {"schema_version": SCHEMA_VERSION, "change": ctx.change_id, "path": ctx.rel, "gates": out}


def render_explain(data: dict[str, Any]) -> str:
    lines = [f"change: {data['change']} ({data['path']})"]
    for gate in data["gates"]:
        mark = f"recorded (seq {gate['seq']})" if gate["recorded"] else "current" if gate["current"] else "ahead"
        lines.append(f"gate {gate['gate']}: {mark}")
        for row in gate["requirements"]:
            unit = f" [{row['unit']}]" if row.get("unit") else ""
            detail = "; ".join(row["errors"]) if row["errors"] else row["instruction"]
            lines.append(f"  {row['state']:<7} {row['id']} ({row['owner']}){unit}" + (f": {detail}" if detail else ""))
    return "\n".join(lines)


# --- the leash's view --------------------------------------------------------------------------


def ready_items(product_root: Path, only: Path | None = None) -> tuple[list[Any], bool]:
    """(the Worker steps every active Change is on, whether `next` halts for the human)."""
    from deltafuse.core.queue import _item_for_step, intake_sources_pending

    found = selections(product_root, only)
    items = [s.item() for s in found if s.owner == "worker" and not s.closing and s.step is not None]
    halted = not items and any(s.owner == "human" for s in found)
    if not found and only is None and intake_sources_pending(product_root):
        # No active Change and an intake source waits: Intake opens one (its request, change.yaml).
        items.append(_item_for_step("intake", change_id=None, path=None, reason="No active Change; start /intake",
                                    intake_pending=intake_sources_pending(product_root)))
    return items, halted


__all__ = [
    "EXIT_HALT", "EXIT_UNREADABLE", "EXIT_WORK", "ProtocolError", "SCHEMA_VERSION", "Selection", "explain",
    "next_payload", "payload", "ready_items", "render_explain", "render_text", "select_change", "selections",
]

