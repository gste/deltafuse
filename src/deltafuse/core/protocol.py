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


# What a fix of the package's own files writes: the Change's structural artifacts, through the Writer.
CHANGE_FILES = (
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


# The Analyze and Specify passes a step item names (the leash and the tests read them).
_PASSES = {"analyzed.routing": "routing", "analyzed.changed": "routing", "analyzed.slices": "slice",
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
    "plan": "The plan (what the Change may change) is a Human Gate. Present it and these choices, and wait. "
    "Do not pick.",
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
    if kind in ("decision", "spec", "plan") or any(c["command"] for c in choices):
        halt = _human_gate_halt(kind, prompt, choices, product_root)
    else:
        halt = {"kind": kind, "prompt": prompt, "choices": choices}
    if outcome.covers is not None:
        halt["covers"] = outcome.covers  # 3.4 П5 (E7): an optional property of contract v1
    return halt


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


# The requirements a Worker answers by writing a kind, and that kind (its form goes into `next --json`).
FORM_KINDS = {"intake.request": "request", "analyzed.routing": "routing", "analyzed.changed": "routing",
              "analyzed.slices": "slice", "specified.slice": "spec-delta", "decomposed.tasks": "task",
              "intake.changed": "request", "decomposed.changed": "task", "decomposed.delta": "task"}


def check_payload(product_root: Path, others: list[Selection]) -> dict[str, Any]:
    """3.4 П6 (section 3.5): no Change is active, a closed Change is in the tree, and the tree as it is has no record of
    a check - the Worker runs `deltafuse check`, which records it (a red one writes an intake)."""
    from deltafuse.core.queue import product_warnings

    return {
        "schema_version": SCHEMA_VERSION, "change": None, "path": None, "gate": None, "step": None, "skill": None,
        "skill_path": None, "requirement": {"id": "product.check", "owner": "worker", "unit": None},
        "instruction": "The tree was not checked since it changed (a merge, a closed Change, a human's commit): run "
        "`deltafuse check` - it judges what the closed Changes pinned and runs the whole suite once (minutes on a large "
        "build); a red check writes an intake, which `next` then proposes as a bugfix Change",
        "errors": [], "read": [], "write": [], "do": ["deltafuse check <product-root>"], "halt": None,
        "waiting": [_waiting_row(s) for s in others], "intake_pending": False,
        "warnings": product_warnings(product_root),
    }


def _pending_intent(product_root: Path) -> str:
    """The `intent` the waiting intake names in its frontmatter (a check's intake: `bugfix`), else the placeholder."""
    from deltafuse.core.check import intake_intent
    from deltafuse.core.queue import pending_intake_sources

    for rel in pending_intake_sources(product_root):
        intent = intake_intent(product_root, rel)
        if intent is not None:
            return intent
    return "<intent>"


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
            intent = _pending_intent(product_root)
            return {
                **base, "change": None, "path": None, "gate": None, "step": "intake", "skill": "intake",
                "skill_path": skill_file(product_root, "intake"),
                "requirement": None,
                "instruction": "An intake source in docs/intake/ waits for a Change: open one for it (`deltafuse new "
                f"<product-root> --title \"<title>\" --intent {intent}`; the Core gives its id), cite the source in "
                "the request's `sources`, and normalize the request",
                "errors": [], "read": envelope_read_globs(item, product_root),
                "write": envelope_write_globs(item, product_root),
                "do": [f'deltafuse new <product-root> --title "<title>" --intent {intent}'],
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
    # 3.4 П3 (B-11): the run the Core will make for this requirement - the command it builds from the
    # human's `workflow.tests`, the tests it selects, the timeout - so the Worker knows what `evidence` or
    # the next `done` starts. Absent where no run is made.
    run = {"run": outcome.run} if outcome is not None and outcome.run and sel.owner != "human" else {}
    # 3.4 П10 (section 2.7, owner's decision 8): the kind the requirement writes, as a form built from
    # core/model.py - what the Core knows filled in, the valid values listed. JSON only.
    kind = FORM_KINDS.get(sel.answer.id) if sel.answer is not None and sel.owner != "human" else None
    if kind is not None:
        from deltafuse.core.model import form

        run["form"] = form(kind, sel.ctx.path, product_root, ident=sel.unit if kind in ("slice", "spec-delta") else None)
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
        **run,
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
        if only is None and not pending and not others:
            from deltafuse.core.check import check_needed

            if check_needed(product_root):
                return check_payload(product_root, others), product_root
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
    if data.get("form"):
        lines.append(f"form: {data['form'].get('kind')} - deltafuse next --json")
    if data.get("run"):
        run = data["run"]
        lines.append(f"run: {' '.join(run.get('command') or [])} (timeout {run.get('timeout')} s)")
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


# --- done ----------------------------------------------------------------------------------------

class Refused(Exception):
    """`done` wrote nothing more and says why (exit 1)."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = list(errors) if errors else [message]


def _gate_act(ctx: gates.Ctx, gate: str) -> dict[str, Any]:
    act: dict[str, Any] = {"gate": gate, "held": [r.id for r in gates.TABLE[gate]]}
    if gate == "decomposed":
        # 3.4 П2: what the Change may change from now on, computed by the Core (core/writeset.py).
        from deltafuse.core.writeset import overlaps

        act["write_set"] = gates.write_set_now(ctx)
        shared = overlaps(ctx.root, ctx.path, act["write_set"])
        if shared:
            act["write_set_overlaps"] = shared
    if gate == "converged":
        # q4 decision D, phase 1 (it was in the verification record, 3.4 П3): the code the Change touched
        # against the capabilities routing named. Recorded, not judged.
        from deltafuse.core.ownership import under_routing

        act["ownership"] = under_routing(ctx.root, ctx.path)
    return act


def _core_requirements(ctx: gates.Ctx, gate: str) -> None:
    """What the Core owns in a gate, done before the gate is recorded (`*.coverage`, `.trace`)."""
    from deltafuse.core.analyze import CoverageError, write_coverage

    if gate in ("analyzed", "implemented", "converged") and (ctx.path / "routing.yaml").is_file():
        try:
            write_coverage(ctx.path, lock=False)
        except CoverageError:
            pass  # analyzed.coverage named it
    if gate == "converged":
        from deltafuse.core.transitions import _record_trace_warnings

        _record_trace_warnings(ctx.path)


def _leash_record(ctx: gates.Ctx, notes: list[str] | None) -> dict[str, Any] | None:
    """What the gate record keeps of the write leash: what `advisory` found and did not refuse, or why
    it could not judge (the `<gate>.scope` requirement refuses under `enforce`)."""
    facts = gates.scope_facts(ctx)
    if facts is None:
        return None
    phase = gates.phase_facts(ctx, ctx.state.current) or {"violations": []}
    found = [v for v in [*phase["violations"], *facts["violations"]] if facts["mode"] != "enforce"]
    if notes is not None:
        notes += [f"leash ({facts['mode']}): {v}" for v in found]
        if facts.get("checked") is False:
            notes.append(f"leash not checked: {facts.get('reason')}")
    if not found and facts.get("checked") is not False:
        return None
    out: dict[str, Any] = {"mode": facts["mode"], "checked": bool(facts.get("checked"))}
    if found:
        out["violations"] = found
    if facts.get("reason"):
        out["reason"] = facts["reason"]
    return out


def _record_gate(ctx: gates.Ctx, gate: str, *, by: str, notes: list[str] | None = None,
                 who: str | None = None) -> dict[str, Any]:
    from deltafuse.core import manifest

    _core_requirements(ctx, gate)
    act = _gate_act(ctx, gate)
    leash = _leash_record(ctx, notes)
    if leash is not None:
        act["leash"] = leash
    if notes is not None:
        # Two live Changes in one tree naming the same paths: a warning, not a refusal (П2, decision 4).
        notes += [f"write set of {ctx.change_id} shares {', '.join(paths)} with {other}"
                  for other, paths in (act.get("write_set_overlaps") or {}).items()]
    copies: dict[str, str] = {}
    if gate == "declared":
        # The tasks' product files before Implement, copied into the Change: a reopened task is
        # declared again against them (core/task_snapshot.py, ref-m04-363-2).
        from deltafuse.core.task_snapshot import declaring_paths, record_declaring_snapshot

        copies = record_declaring_snapshot(ctx.root, ctx.path)
        act["copied"] = declaring_paths(ctx.path)
    # Every gate record carries the manifest of the code, the specification and the Change (`tree`):
    # what Specify accepted, what Declare found, what changed in a step (3.4 П1).
    tree = manifest.record_tree(ctx.root, ctx.path, write_set=act.get("write_set"))
    return receipts.append(ctx.path, change=ctx.change_id, kind="gate", act=act, paths=copies, tree=tree, by=by,
                           who=who)


def record_gates(change_dir: Path, *, by: str = "worker", notes: list[str] | None = None,
                 who: str | None = None) -> list[str]:
    """While every requirement of the current gate holds: do its Core requirements, judge the write
    leash, record the gate, go on - the one loop `done` and the human's acceptance share. The caller
    holds the product mutation lock. Raises Refused when the leash (enforce) refuses a gate."""
    recorded: list[str] = []
    acted: set[str] = set()
    while True:
        ctx = gates.Ctx(change_dir)
        gate = ctx.state.current
        if gate is None or ctx.state.chain_errors or ctx.state.closed is not None:
            return recorded
        answer = gates.first_unmet(ctx)
        if answer is not None:
            outcome = answer.outcome
            if answer.owner == "core" and outcome is not None and outcome.act is not None and answer.id not in acted:
                # 3.4 П3: a requirement the Core fulfils itself (the whole suite): do it, then ask again.
                acted.add(answer.id)
                _core_act(answer, recorded)
                continue
            if answer.requirement.id.endswith(gates.LEASH_REQUIREMENTS) and answer.outcome.errors:
                # The gate's own facts hold and only the leash refuses (workflow.leash: enforce).
                raise Refused(
                    f"gate '{gate}' refused by the write leash (workflow.leash: enforce): "
                    + "; ".join(answer.outcome.errors),
                    list(answer.outcome.errors),
                )
            return recorded
        _record_gate(ctx, gate, by=by, notes=notes, who=who)
        recorded.append(gate)


def _core_act(answer: gates.Answer, recorded: list[str]) -> None:
    from deltafuse.core.test_runs import TestRunError

    try:
        answer.outcome.act()
    except TestRunError as ex:
        raise Refused(f"{answer.id}: the Core could not start the run: {ex}") from ex
    recorded.append(f"run {answer.id}")


def _record_bit(ctx: gates.Ctx, answer: gates.Answer) -> str:
    """The step's `done` record: the step, and the slice for Specify."""
    step = answer.requirement.step
    unit = answer.outcome.unit if answer.outcome is not None and answer.requirement.unit == "slice" else None
    receipts.append(ctx.path, change=ctx.change_id, kind="done", act={"step": step, "unit": unit})
    return f"done {step}" + (f" {unit}" if unit else "")


ISSUE_NOTE_MAX = 4000


def issue(start: Path | str, *, task: str | None = None, note: str | None = None) -> dict[str, Any]:
    """`deltafuse issue <change> [--task <ID>] --note "<what is wrong>"` (3.4 П5, section 2.7): the Worker's
    problem it cannot solve in its step, one record `issue` for the human. `next` then halts (`open.issues`)
    until a verdict of the human answers it: a return, a cancelled task, a dismissal, a close.

    One issue is open at a time. On a task, the checks `done --blocked` had stay - the facts that caught a
    rewritten oracle (Gemma 31B, cls-g31-m03): the oracle as Red froze it is unchanged, and in Implement a
    Green was tried against it. The same issue again after the human dismissed it - the same step, task and
    subject (`digest`) - is refused. Raises Refused (exit 1) or ProtocolError (exit 2)."""
    from deltafuse.core.artifact_lock import ProductMutationLock
    from deltafuse.core.fsm import find_repo_root, frozen_oracle_errors
    from deltafuse.core.transitions import TransitionError, _artifact_file, green_attempt_error

    change_dir = Path(start).resolve()
    if not (change_dir / "change.yaml").is_file():
        raise ProtocolError(f"not a Change directory (no change.yaml): {change_dir}")
    text = (note or "").strip()
    if not text:
        raise Refused('an issue says what is wrong: --note "<what is wrong>"; nothing was written')
    if len(text) > ISSUE_NOTE_MAX:
        raise Refused(f"--note is longer than {ISSUE_NOTE_MAX} characters; nothing was written")
    root = find_repo_root(change_dir)
    with ProductMutationLock(root):
        state = gates.fold(change_dir)
        if state.chain_errors:
            raise ProtocolError(f"the journal of {state.change_id} is damaged: " + "; ".join(state.chain_errors[:3]))
        if state.closed is not None or state.archived is not None or state.current is None:
            raise ProtocolError(f"{state.change_id} is closed")
        if state.issue is not None:
            raise Refused(f"an issue of {state.change_id} is open (seq {state.issue.get('seq')}): the human answers it "
                          "first; nothing was written")
        ctx = gates.Ctx(change_dir, state=state)
        step = gates.GATE_STEP[state.current]
        task_id: str | None = None
        if task:
            try:
                _, task_id = _artifact_file(change_dir / "tasks", task, "task")
            except TransitionError as ex:
                raise Refused(str(ex)) from ex
            red = change_dir / "evidence" / "red" / f"{task_id}.yaml"
            if ctx.record("red", task_id) is not None:
                changed = frozen_oracle_errors(red, root, f"Red of {task_id}")
                if changed:
                    raise Refused(
                        f"no issue is raised on {task_id} while its declared oracle is changed ({'; '.join(changed)}): "
                        "restore the tests as Red froze them; raise it only if that declared oracle itself is wrong")
            if step == "implement":
                no_attempt = green_attempt_error(change_dir, root, task_id)
                if no_attempt:
                    raise Refused(no_attempt)
        digest = (gates.subject_digest(ctx, step, task_id) if step in gates.RETURN_STEPS
                  else gates.subject_digest(ctx, "implement", task_id))
        for row in state.rows:
            act = row.get("act") or {}
            if row.get("kind") != "decide" or act.get("decision") != "dismissed":
                continue
            raised = next((r for r in state.rows if r.get("seq") == act.get("issue")), None)
            was = (raised or {}).get("act") or {}
            if (was.get("step"), was.get("task"), was.get("digest")) == (step, task_id, digest):
                raise Refused(f"the human dismissed this issue (seq {act.get('issue')}): {act.get('note')}. Nothing "
                              "changed since: do the step, or change what the issue is about; nothing was written")
        act = {"step": step, "note": text, "digest": digest}
        if task_id:
            act["task"] = task_id
        row = receipts.append(change_dir, change=state.change_id, kind="issue", act=act)
    return {"ok": True, "issue": row["seq"], "step": step, "task": task_id, "change": state.change_id}


def done(start: Path | str) -> tuple[dict[str, Any], int]:
    """`deltafuse done <change>`: record what now holds; answer as `next` does for the Change.

    Exit 0: something was recorded, or the next requirement is the Worker's work still ahead;
    1: nothing was recorded and the first requirement has errors, or is the human's; 2 (raised as
    ProtocolError): the product or the Change cannot be moved."""
    from deltafuse.core.artifact_lock import ProductMutationLock
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.lock import product_pin_errors

    change_dir = Path(start).resolve()
    if not (change_dir / "change.yaml").is_file():
        raise ProtocolError(f"not a Change directory (no change.yaml): {change_dir}")
    root = find_repo_root(change_dir)
    pin = product_pin_errors(root)
    if pin:
        raise ProtocolError("the product's lock does not match: " + "; ".join(pin))
    recorded: list[str] = []
    refused: list[str] = []
    notes: list[str] = []
    with ProductMutationLock(root):
        state = gates.fold(change_dir)
        if state.chain_errors:
            raise ProtocolError(f"the journal of {state.change_id} is damaged: " + "; ".join(state.chain_errors[:3]))
        if state.archived is not None or state.closed is not None or state.current is None:
            try:
                recorded += _finish_close(change_dir, state)
            except Refused as ex:
                refused = ex.errors
            if not recorded and not refused:
                raise ProtocolError(f"{state.change_id} is closed")
        else:
            ctx = gates.Ctx(change_dir, state=state)
            answer = gates.first_unmet(ctx)
            try:
                if answer is not None and answer.requirement.bit and answer.outcome is not None \
                        and answer.outcome.state == "missing":
                    recorded.append(_record_bit(ctx, answer))
                recorded += [g if g.startswith("run ") else f"gate {g}"
                             for g in record_gates(change_dir, notes=notes)]
                if gates.fold(change_dir).current is None:
                    recorded += _finish_close(change_dir, gates.fold(change_dir))
            except Refused as ex:
                refused = ex.errors
    if (change_dir / "change.yaml").is_file():
        data, _ = next_payload(change_dir)
    else:
        data = {"schema_version": SCHEMA_VERSION, "change": state.change_id, "path": None, "gate": None,
                "step": None, "skill": None, "skill_path": None, "requirement": None,
                "instruction": f"{state.change_id} converged and is archived", "errors": [], "read": [],
                "write": [], "do": [], "halt": None, "waiting": [], "warnings": []}
    data["recorded"] = recorded
    if notes:
        data["leash"] = notes
    if refused:
        data["errors"] = refused + list(data.get("errors") or [])
    if recorded and not refused:
        return data, EXIT_WORK
    req = data.get("requirement") or {}
    if refused or data.get("errors") or req.get("owner") == "human" or (data.get("halt") or {}).get("kind") not in (None, "done"):
        return data, EXIT_HALT
    return data, EXIT_WORK


def _finish_close(change_dir: Path, state: gates.Fold) -> list[str]:
    """Move a converged or closed Change to the archive (decision 1)."""
    from deltafuse.core.archiver import ArchivalError, archive_change

    if Path(change_dir).parent.name != "changes" or "archive" in Path(change_dir).parts[-4:-1]:
        return []
    if state.closed is None:
        # A converged Change still stands on answered Decisions (FL-5): the prefix is asked again
        # before it leaves (a Decision accepted by hand after `converged` stops the archive).
        unmet = gates.first_unmet(gates.Ctx(change_dir, state=state), None)
        if unmet is not None:
            raise Refused(f"{state.change_id} is not archived: {unmet.id}: "
                          + "; ".join(unmet.outcome.errors or [unmet.outcome.instruction]))
    try:
        dest = archive_change(change_dir)
    except ArchivalError as ex:
        raise Refused(str(ex)) from ex
    root = gates.Ctx(dest).root
    out = [f"archive {receipts.rel_to(root, dest)}"]
    if state.closed is None:
        # 3.4 П6 (section 3.5): the tree its `converged` suite ran on is checked - no second run for `next`.
        from deltafuse.core.check import record_at_close

        if record_at_close(root, dest) is not None:
            out.append("check: the tree is green (the suite of `converged`)")
    return out


__all__ = [
    "EXIT_HALT", "EXIT_UNREADABLE", "EXIT_WORK", "ProtocolError", "SCHEMA_VERSION", "Selection", "explain",
    "next_payload", "payload", "ready_items", "render_explain", "render_text", "select_change", "selections",
    "done", "issue", "record_gates", "Refused",
]

