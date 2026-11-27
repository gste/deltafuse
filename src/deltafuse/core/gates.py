"""One gate table, and a Change's state folded from its records (3.4 П9, М1 of the idea audit).

Until 3.3 the lifecycle was defined in some two dozen places: statuses in four schemas, two
transition tables, the queue's own seven sets of statuses, the board's columns, the leash's
gate-to-step map. The queue read statuses and asked the gate once; the gate read facts and hid
its own errors when the queue would "sort them out later". One situation had two answers.

Now a gate is an ordered list of requirements `(id, fact, owner, instruction, do)`. Nothing about
a Change, a task or a slice is stored as a status: the state is folded from the Change's journal
(`receipts.jsonl`) and the facts on disk. The first requirement that does not hold answers both
questions - "what is next, and whose is it" (`deltafuse next`) and "may this gate be recorded"
(`deltafuse done`: when none is left).

A requirement holds (`None`), or answers with an `Outcome`:

* ``missing`` - the work is not there yet and nothing on disk is wrong;
* ``errors`` - something on disk is wrong and has to be fixed;
* ``human`` - only the human answers it (a halt).

The difference between ``missing`` and ``errors`` is what `done` exits with, and what the bench
counts as a retry.

Intake, Decompose and each slice of Specify are open steps: only the Worker knows it wrote the
last claim, task or requirement. For them a requirement is a *bit* - a `done` record of the step
(and the slice) - and it stands last in its gate, so that `next` names the facts first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from deltafuse.core import receipts

GATES: tuple[str, ...] = (
    "intake",
    "analyzed",
    "specified",
    "decomposed",
    "declared",
    "implemented",
    "converged",
)
GATE_STEP: dict[str, str] = {
    "intake": "intake",
    "analyzed": "analyze",
    "specified": "specify",
    "decomposed": "decompose",
    "declared": "declare",
    "implemented": "implement",
    "converged": "verify",
}
STEP_GATE: dict[str, str] = {step: gate for gate, step in GATE_STEP.items()}
OWNERS = ("worker", "human", "core")
UNITS = (None, "capability", "slice", "task")
# The halt kinds of contract v2 a human requirement stops with.
HALT_KINDS = ("decision", "spec", "plan", "blocked", "done")



def gate_index(gate: str) -> int:
    return GATES.index(gate)


# --- outcomes -------------------------------------------------------------------------------------


@dataclass
class Outcome:
    """Why a requirement does not hold (yet)."""

    state: str  # missing | errors | human
    instruction: str = ""
    errors: list[str] = field(default_factory=list)
    unit: str | None = None
    do: list[str] = field(default_factory=list)
    halt: str | None = None  # halt kind for a human requirement
    choices: list[tuple[str, str, str | None]] = field(default_factory=list)  # (id, label, command)
    # 3.4 П5 (section 2.8, E7): what the human accepts at the `spec` halt - the difference and the cited sections.
    covers: dict[str, Any] | None = None
    read: list[str] | None = None
    write: list[str] | None = None
    task_path: str | None = None
    # 3.4 П3: the run the Core makes for this requirement (`next --json` `run`, B-11), and for a `core`
    # requirement the act `done` performs before it asks again (the whole suite).
    run: dict[str, Any] | None = None
    act: Callable[[], Any] | None = field(default=None, compare=False, repr=False)


def missing(instruction: str, *, unit: str | None = None, do: Iterable[str] = (), **kw: Any) -> Outcome:
    return Outcome("missing", instruction, unit=unit, do=list(do), **kw)


def errors_of(found: list[str], instruction: str = "", *, unit: str | None = None, do: Iterable[str] = (),
              **kw: Any) -> Outcome | None:
    if not found:
        return None
    return Outcome("errors", instruction or "fix what the errors name", errors=list(found), unit=unit,
                   do=list(do), **kw)


def human(kind: str, instruction: str, choices: Iterable[tuple[str, str, str | None]] = (), *,
          unit: str | None = None, errors: Iterable[str] = ()) -> Outcome:
    return Outcome("human", instruction, errors=list(errors), unit=unit, halt=kind, choices=list(choices))


@dataclass(frozen=True)
class Requirement:
    id: str
    gate: str | None  # None: the common prefix `open.*`
    owner: str
    unit: str | None
    fact: str
    check: Callable[["Ctx"], Outcome | None]
    bit: bool = False

    @property
    def step(self) -> str | None:
        return GATE_STEP.get(self.gate) if self.gate else None


# --- the fold -------------------------------------------------------------------------------------


@dataclass
class Fold:
    """What a Change's journal says now, read in `seq` order."""

    change_id: str
    rows: list[dict[str, Any]]
    chain_errors: list[str]
    held: dict[str, dict[str, Any]] = field(default_factory=dict)  # gate -> its `gate` record
    bits: dict[tuple[str, str | None], dict[str, Any]] = field(default_factory=dict)
    verdicts: list[dict[str, Any]] = field(default_factory=list)  # standing `decide` records
    issue: dict[str, Any] | None = None  # the Worker's open issue: no verdict of the human after it (3.4 П5)
    voids: list[dict[str, Any]] = field(default_factory=list)  # `decide` records with void_from
    archived: dict[str, Any] | None = None
    closed: dict[str, Any] | None = None

    @property
    def current(self) -> str | None:
        """The first gate after the last one recorded; None once `converged` is recorded."""
        if not self.held:
            return GATES[0]
        last = max(gate_index(g) for g in self.held)
        return GATES[last + 1] if last + 1 < len(GATES) else None

    @property
    def last_gate(self) -> str | None:
        if not self.held:
            return None
        return GATES[max(gate_index(g) for g in self.held)]

    def bit(self, step: str, unit: str | None = None) -> dict[str, Any] | None:
        return self.bits.get((step, unit))

    def verdict_on(self, subject: str) -> dict[str, Any] | None:
        """The human's standing word on a subject (3.4 П5, section 2.2): the latest verdict on it no later
        verdict voided."""
        for row in reversed(self.verdicts):
            if (row.get("act") or {}).get("subject") == subject:
                return row
        return None

    def spec_verdict(self) -> dict[str, Any] | None:
        return self.verdict_on("spec")

    def task_verdict(self, task: str) -> dict[str, Any] | None:
        return self.verdict_on(f"task:{task}")

    def last_void(self) -> dict[str, Any] | None:
        return self.voids[-1] if self.voids else None


# --- the human's verdict: one record, its subject and the gate it stands on (3.4 П5) ------------------


@dataclass(frozen=True)
class Subject:
    """A subject of the human's verdict (section 2.2): the gate it stands on, the step `return --to` names,
    what is written again, and what its digest `was` is taken over."""

    name: str
    gate: str
    step: str
    writes: str
    digest_of: str


# One table: `void_from` of a return, the Writer's "the step is closed", the halts' choices and
# docs/state-machine.md are built from it.
SUBJECTS: tuple[Subject, ...] = (
    Subject("request", "intake", "intake", "the request (claims)", "the request's claims"),
    Subject("routing", "analyzed", "analyze", "routing, slices", "routing.yaml and the slices"),
    Subject("spec", "specified", "specify", "spec-delta, the specification files", "the difference and spec-delta.md"),
    Subject("plan", "decomposed", "decompose", "tasks", "the write set (`write_set.digest`)"),
    Subject("task", "declared", "declare", "the task's Red", "the task's oracle as Red froze it"),
    Subject("task", "implemented", "implement", "the task's Green", "the task's product files"),
)
RETURN_STEPS: dict[str, Subject] = {row.step: row for row in SUBJECTS}
GATE_SUBJECT: dict[str, Subject] = {row.gate: row for row in SUBJECTS}
# What a verdict decides; `rejected` answers a Decision only.
DECISIONS = ("accepted", "returned", "cancelled", "closed", "dismissed", "rejected")


def subject_of(step: str, task: str | None = None) -> str:
    """The subject a return to *step* (and *task*) names: `task:<ID>`, or `tasks` for every task."""
    row = RETURN_STEPS[step]
    if row.name != "task":
        return row.name
    return f"task:{task}" if task else "tasks"


def verdict_gate(act: dict[str, Any]) -> str | None:
    """The gate a verdict stands on (section 2.2): a return - the gate it voids from; an accepted
    specification or plan - its gate. A later verdict that voids from that gate or an earlier one drops it;
    the other verdicts (a cancelled task, a Decision, a close, a dismissal) stand on none."""
    decision = act.get("decision")
    if decision == "returned":
        gate = act.get("void_from")
        return gate if isinstance(gate, str) and gate in GATES else None
    if decision == "accepted":
        return {"spec": "specified", "plan": "decomposed"}.get(str(act.get("subject")))
    return None


def _digest(value: Any) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(receipts.canonical(value)).hexdigest()


def subject_digest(ctx: "Ctx", step: str, task: str | None = None) -> str:
    """The digest of a subject as it is now (section 2.2, `was`): what the human saw when they decided,
    and what a proposal must differ from after the human returned it."""
    if step == "intake":
        from deltafuse.core.model import request_claim_rows

        return _digest(request_claim_rows(ctx.path))
    if step == "analyze":
        files = [ctx.path / "routing.yaml", *sorted((ctx.path / "slices").glob("*.md"))]
        return _digest({receipts.rel_to(ctx.root, f): receipts.file_digest(f) for f in files})
    if step == "specify":
        return _digest({"delta": ctx.difference, "prose": receipts.file_digest(ctx.delta)})
    if step == "decompose":
        return str(write_set_now(ctx).get("digest"))
    tasks = [task] if task else list(ctx.tasks)
    if step == "declare":
        oracles: dict[str, Any] = {}
        for tid in tasks:
            red = ctx.record("red", tid) or {}
            oracles[tid] = red.get("red_oracle_tests") or red.get("red_oracle")
        return _digest(oracles)
    from deltafuse.core.task_snapshot import task_product_paths

    files_now: dict[str, str] = {}
    for tid in tasks:
        meta = (ctx.tasks.get(tid) or (None, {}))[1]
        for rel in task_product_paths(meta):
            files_now[rel] = receipts.file_digest(ctx.root / rel)
    return _digest(files_now)


def void_from_of(row: dict[str, Any]) -> str | None:
    """The first gate a `decide` record voids, or None."""
    if row.get("kind") != "decide":
        return None
    act = row.get("act") or {}
    gate = act.get("void_from")
    return gate if isinstance(gate, str) and gate in GATES else None


def fold_rows(rows: list[dict[str, Any]], change_id: str, chain_errors: list[str] | None = None) -> Fold:
    state = Fold(change_id=change_id, rows=rows, chain_errors=list(chain_errors or []))
    for row in rows:
        kind, act = row.get("kind"), row.get("act") or {}
        if kind == "gate":
            gate = act.get("gate")
            if gate in GATES:
                current = state.current
                if current is not None and gate_index(gate) > gate_index(current):
                    # df-gates #8: a gate recorded out of turn (one `converged` right after Intake).
                    state.chain_errors.append(
                        f"receipts.jsonl record seq {row.get('seq')}: gate '{gate}' is recorded before "
                        f"'{current}' - out of turn"
                    )
                state.held[gate] = row
        elif kind == "done":
            step, unit = act.get("step"), act.get("unit")
            if isinstance(step, str):
                state.bits[(step, unit if isinstance(unit, str) else None)] = row
        elif kind == "issue":
            state.issue = row
        elif kind == "decide":
            gate = void_from_of(row)
            if gate is not None:
                first = gate_index(gate)
                state.held = {g: r for g, r in state.held.items() if gate_index(g) < first}
                state.bits = {
                    (s, u): r for (s, u), r in state.bits.items()
                    if s not in STEP_GATE or gate_index(STEP_GATE[s]) < first
                }
                state.verdicts = [
                    r for r in state.verdicts
                    if (stands := verdict_gate(r.get("act") or {})) is None or gate_index(stands) < first
                ]
                state.voids.append(row)
            state.verdicts.append(row)
            state.issue = None  # any later verdict of the human answers the Worker's issue (section 2.7)
            subject = str(act.get("subject") or "")
            if subject == "change" and act.get("decision") == "closed":
                state.closed = row
        elif kind == "archive":
            state.archived = row
    return state


def fold(change_dir: Path | str) -> Fold:
    """The Change's state from its journal; the chain is checked first (`open.chain`)."""
    change_dir = Path(change_dir)
    change_id = _change_id(change_dir)
    path = receipts.journal_path(change_dir)
    if not path.is_file():
        return fold_rows([], change_id)
    rows, problems = receipts.parse_journal(path.read_text(encoding="utf-8"))
    broken = receipts.chain_errors_of(rows, change_id=change_id, problems=problems)
    if broken:
        return Fold(change_id=change_id, rows=rows, chain_errors=broken)
    return fold_rows(rows, change_id)


def _change_id(change_dir: Path) -> str:
    try:
        data = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        data = None
    cid = data.get("id") if isinstance(data, dict) else None
    return str(cid) if isinstance(cid, str) and cid else change_dir.name


# --- the context a requirement reads ---------------------------------------------------------------


class Ctx:
    """One Change as the requirements read it; every fact is computed once."""

    def __init__(self, change_dir: Path | str, *, state: Fold | None = None) -> None:
        from deltafuse.core.fsm import find_repo_root

        self.path = Path(change_dir).resolve()
        self.root = find_repo_root(self.path)
        self.rel = receipts.rel_to(self.root, self.path)
        self.state = state if state is not None else fold(self.path)
        self.change_id = self.state.change_id
        self._cache: dict[str, Any] = {}

    def cached(self, key: str, make: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    # what the Change says about itself
    @property
    def change_data(self) -> dict[str, Any] | None:
        def load() -> dict[str, Any] | None:
            try:
                data = yaml.safe_load((self.path / "change.yaml").read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                return None
            return data if isinstance(data, dict) else None

        return self.cached("change_data", load)

    @property
    def route(self) -> str:
        from deltafuse.core.context import load_change_route

        return self.cached("route", lambda: load_change_route(self.path)[0] or "code")

    @property
    def difference(self) -> dict[str, str] | None:
        """The Change's difference to the specification (3.4 П10, core/spec_acceptance.py); None when no
        record of the Change holds the sections to take it against (`deltafuse new` writes them, 3.4 П4)."""
        from deltafuse.core.spec_acceptance import difference

        return self.cached("difference", lambda: difference(self.path, self.root))

    @property
    def delta(self) -> Path:
        return self.path / "spec-delta.md"

    @property
    def delta_rel(self) -> str:
        return f"{self.rel}/spec-delta.md"

    @property
    def tasks(self) -> dict[str, tuple[Path, dict[str, Any]]]:
        """Task id -> (file, frontmatter), in the order a Worker takes them: `depends_on`, then number."""
        return self.cached("tasks", lambda: _ordered_tasks(self.path))

    @property
    def slices(self) -> list[tuple[str, dict[str, Any]]]:
        from deltafuse.core.frontmatter import iter_frontmatter

        def load() -> list[tuple[str, dict[str, Any]]]:
            rows = [
                (meta["id"], meta) for _, meta in iter_frontmatter(self.path / "slices")
                if isinstance(meta.get("id"), str)
            ]
            return sorted(rows, key=lambda row: row[0])

        return self.cached("slices", load)

    def task_state(self, task: str) -> str:
        return self.cached(f"task:{task}", lambda: _task_state(self, task))

    def live_tasks(self) -> list[str]:
        return [tid for tid in self.tasks if self.task_state(tid) not in ("cancelled", "superseded")]

    def task_rel(self, task: str) -> str | None:
        found = self.tasks.get(task)
        return receipts.rel_to(self.root, found[0]) if found else None

    @property
    def current_revision(self) -> str:
        from deltafuse.core.manifest import base_revision

        return self.cached("rev", lambda: base_revision(self.root, self.path))

    def record(self, phase: str, task: str | None = None) -> dict[str, Any] | None:
        """A task's Red or Green record - None when there is none, or a return of the human that names the task
        came after it was taken (3.4 П5, section 2.3: `after`)."""
        def load() -> dict[str, Any] | None:
            found = _load_mapping(self.path / "evidence" / phase / f"{task}.yaml")
            if found is not None and task is not None and returned_after(self.state, found, phase, task) is not None:
                return None
            return found

        return self.cached(f"ev:{phase}:{task}", load)


def returned_after(state: Fold, record: dict[str, Any], phase: str, task: str) -> dict[str, Any] | None:
    """The return of the human that names *task* and came after its *phase* record was taken, or None (3.4 П5,
    section 2.3). The record's `after` is the digest of the last journal record when it was taken: the journal
    orders it, no clock. A record without `after` is taken before any return. A Red counts until a return to
    Declare names the task (or every task); a Green until any return names it or every task."""
    seq_of = {row.get("digest"): int(row.get("seq") or 0) for row in state.rows}
    taken = seq_of.get(record.get("after"), 0)
    for row in reversed(state.voids):
        act = row.get("act") or {}
        if act.get("decision") != "returned" or int(row.get("seq") or 0) <= taken:
            continue
        if act.get("task") not in (None, task):
            continue
        if phase == "green" or act.get("to") == "declare":
            return row
    return None


def _load_mapping(path: Path) -> dict[str, Any] | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _task_number(task_id: str) -> tuple[int, str]:
    digits = "".join(c for c in task_id.split("-", 1)[-1] if c.isdigit())
    return (int(digits) if digits else 0, task_id)


def _ordered_tasks(change_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    from deltafuse.core.frontmatter import iter_frontmatter
    from deltafuse.core.graph import DependencyCycleError

    found = {
        meta["id"]: (path, meta) for path, meta in iter_frontmatter(change_dir / "tasks")
        if isinstance(meta.get("id"), str)
    }
    order = sorted(found, key=_task_number)
    graph = {tid: [d for d in (found[tid][1].get("depends_on") or []) if isinstance(d, str)] for tid in order}
    try:
        ordered = _stable_topological(graph, order)
    except DependencyCycleError:
        ordered = order  # the package check names the cycle
    return {tid: found[tid] for tid in ordered}


def _stable_topological(graph: dict[str, list[str]], order: list[str]) -> list[str]:
    from deltafuse.core.graph import DependencyCycleError

    done: list[str] = []
    left = list(order)
    while left:
        ready = [tid for tid in left if all(dep not in graph or dep in done for dep in graph[tid])]
        if not ready:
            raise DependencyCycleError(left)
        done.append(ready[0])
        left.remove(ready[0])
    return done


def _task_state(ctx: Ctx, task: str) -> str:
    """A task's state, computed (3.4 П9): no status is stored."""
    closed = ctx.cached("closed", lambda: closed_tasks(ctx.path))
    if task in closed:
        return closed[task]
    red = ctx.record("red", task)
    if is_preserves(ctx, task):
        # 3.4 П4: no Red, no Green - implemented once the product changed and the tests stand.
        return "pending" if _preserves_errors(ctx, task) else "implemented"
    if _implemented(ctx, task):
        return "implemented"
    if red is not None and not _red_errors(ctx, task):
        return "declared"
    return "pending"


def _implemented(ctx: Ctx, task: str) -> bool:
    """3.4 П3: a Green the Core ran passed; no freshness per task - the final suite run shows nothing
    broke (owner's decision 5)."""
    record = ctx.record("green", task)
    return record is not None and record.get("schema_version") == 4 and record.get("result") == "passed"


def is_preserves(ctx: Ctx, task: str) -> bool:
    """The task keeps the behaviour (`requirement_delta: preserves`, 3.4 П4): no Red, no Green."""
    meta = (ctx.tasks.get(task) or (None, {}))[1]
    return str(meta.get("requirement_delta") or "").strip().lower() == "preserves"


def _preserves_errors(ctx: Ctx, task: str) -> list[str]:
    from deltafuse.core.test_runs import preserves_errors

    return ctx.cached(f"preserves:{task}", lambda: preserves_errors(ctx.path, task, ctx.root))


def _red_errors(ctx: Ctx, task: str) -> list[str]:
    from deltafuse.core.fsm import declared_red_errors

    return ctx.cached(f"red:{task}", lambda: declared_red_errors(ctx.path, task, ctx.root))


def closed_tasks(change_dir: Path | str) -> dict[str, str]:
    """Task id -> `cancelled` (the human's standing verdict) or `superseded` (an already-green Red on
    a task that changes no requirement): the tasks no gate asks anything of. Cheap - no Red is judged."""
    from deltafuse.core.frontmatter import iter_frontmatter

    change_dir = Path(change_dir)
    state = fold(change_dir)
    out: dict[str, str] = {}
    for _, meta in iter_frontmatter(change_dir / "tasks"):
        tid = meta.get("id")
        if not isinstance(tid, str):
            continue
        verdict = state.task_verdict(tid)
        if verdict is not None and (verdict.get("act") or {}).get("decision") == "cancelled":
            out[tid] = "cancelled"
            continue
        red = _load_mapping(change_dir / "evidence" / "red" / f"{tid}.yaml")
        if red is not None and red.get("result") == "already-green" and str(
            meta.get("requirement_delta") or ""
        ).strip().lower() == "none":
            out[tid] = "superseded"
    return out


def task_states(change_dir: Path | str) -> dict[str, str]:
    """Every task's computed state (section 3.3), in the order a Worker takes them."""
    ctx = Ctx(change_dir)
    return {tid: ctx.task_state(tid) for tid in ctx.tasks}


# --- commands a requirement hands out --------------------------------------------------------------


def _done(ctx: Ctx) -> str:
    return f"deltafuse done {ctx.rel}"


def _who(row: dict[str, Any]) -> str:
    who = str(row.get("who") or "").strip()
    return f" ({who.split(' <', 1)[0]})" if who else ""


def standing_return(ctx: Ctx, gate: str) -> dict[str, Any] | None:
    """The human's return that voided *gate* and still stands on it (3.4 П5): the latest standing verdict
    with `void_from` this gate - a later return to an earlier step drops it, as it drops the gate."""
    for row in reversed(ctx.state.verdicts):
        act = row.get("act") or {}
        if act.get("decision") == "returned" and act.get("void_from") == gate:
            return row
    return None


def standing_note(ctx: Ctx, gate: str) -> str:
    """The human's reason, for the instruction of the first unmet requirement of the step it concerns (3.4 П5,
    section 2.4): while the step is open, the return that voided its gate (with who returned it, the task,
    the product files put back); the answers to this Change's Decisions and the dismissal of an issue given
    since the step began. One function - it replaces the rejected plan's note, the gap pass and the reopened
    task's text."""
    if gate in ctx.state.held:
        return ""
    parts: list[str] = []
    back = standing_return(ctx, gate)
    if back is not None and back is ctx.state.last_void():
        act = back.get("act") or {}
        what = str(act.get("task") or "the Change")
        text = f"The human{_who(back)} returned {what} to {GATE_STEP[gate].capitalize()}"
        note = str(act.get("note") or "").strip()
        text += f": {note}" if note else ""
        restored = sorted(str(p) for p, d in (back.get("paths") or {}).items())
        if restored:
            text += f"; its product files are back as the declared gate found them ({', '.join(restored)})"
        parts.append(text)
    began = max([int(r.get("seq") or 0) for r in ctx.state.held.values()] + [int(back.get("seq") or 0)
                                                                         if back is not None else 0])
    for row in ctx.state.verdicts:
        act = row.get("act") or {}
        if int(row.get("seq") or 0) <= began or not str(act.get("note") or "").strip():
            continue
        subject = str(act.get("subject") or "")
        if subject.startswith("decision:"):
            parts.append(f"The human{_who(row)} answered {subject.split(':', 1)[1]} ({act.get('decision')}): "
                         f"{str(act['note']).strip()}")
        elif act.get("decision") == "dismissed":
            parts.append(f"The human{_who(row)} dismissed the issue: {str(act['note']).strip()}")
    return "".join(f". {p}" for p in parts)


def _write(ctx: Ctx, kind: str) -> str:
    return f"deltafuse artifact write --kind {kind} --change {ctx.rel} --input .deltafuse/tmp/<file>.json"


def _evidence(ctx: Ctx, phase: str, task: str | None = None) -> str:
    flag = f" --task {task}" if task else ""
    return f"deltafuse evidence {ctx.rel} --phase {phase}{flag}"  # 3.4 П3: the Core builds the command


def _runner(ctx: Ctx) -> Any:
    from deltafuse.core.test_runs import load

    templates = ctx.cached("runner", lambda: load(ctx.root))
    return templates if templates is not None and templates.runs_tests else None


def _suite_outcome(ctx: Ctx, *, role: str, instruction: str) -> tuple[Any, Outcome | None]:
    """(the suite record of the current code, or the `missing` outcome whose act runs it)."""
    from deltafuse.core import test_runs

    templates = _runner(ctx)
    # 3.4 П4: the baseline runs on the tree with the write set `decomposed` records, so its key is the gate's
    # manifest - the "before" of a `preserves` task, and no second run on the same tree after the gate.
    write_set = write_set_now(ctx) if role == "baseline" else None
    record = test_runs.suite_record(ctx.path, ctx.root, templates,
                                    test_runs.current_code_digest(ctx.root, ctx.path, write_set=write_set))
    if record is not None:
        return record, None
    path, root = ctx.path, ctx.root
    return None, Outcome(
        "missing", instruction, do=[_done(ctx)],
        run=test_runs.run_description(root, path, templates, baseline=role == "baseline"),
        act=lambda: test_runs.run_suite(path, root, templates, role=role, held=True, write_set=write_set),
    )


def _decide(ctx: Ctx, args: str) -> str:
    return f"deltafuse decide {ctx.rel} {args}"


def _return(ctx: Ctx, args: str) -> str:
    """The human's way back to a step (3.4 П5): `deltafuse return <change> --to <step> ...`."""
    return f"deltafuse return {ctx.rel} {args}"


# --- the common prefix ---------------------------------------------------------------------------


def _pin(ctx: Ctx) -> tuple[list[str], list[str]]:
    """(the pin's errors, the 3.3 journals' refusal): the one pin check, asked once for both (3.4 П11)."""
    from deltafuse.core.lock import product_pin_errors

    def split() -> tuple[list[str], list[str]]:
        found = product_pin_errors(ctx.root)
        legacy = [e for e in found if e.startswith(receipts.LEGACY_REFUSAL)]
        return [e for e in found if e not in legacy], legacy

    return ctx.cached("pin", split)


def _open_pin(ctx: Ctx) -> Outcome | None:
    found = _pin(ctx)[0]
    if not found:
        return None
    return human("blocked", "this Core is not the one the product pins: run the pinned Core, or have the "
                 "human upgrade the product (`deltafuse init <product-root> --force`)", errors=found)


def _open_legacy(ctx: Ctx) -> Outcome | None:
    refusal = _pin(ctx)[1]
    if not refusal:
        return None
    return human("blocked", "the product keeps the 3.3 journals: the human upgrades it with "
                 "`deltafuse init <product-root> --force`", errors=refusal)


def _open_chain(ctx: Ctx) -> Outcome | None:
    if not ctx.state.chain_errors:
        return None
    return human(
        "blocked",
        f"the journal of {ctx.change_id} is damaged: the human restores {ctx.rel}/{receipts.JOURNAL} from git",
        errors=[f"{ctx.change_id}: {e}" for e in ctx.state.chain_errors],
    )


def _open_change(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.model import CHANGE_ID

    change_file = ctx.path / "change.yaml"
    try:
        data = yaml.safe_load(change_file.read_text(encoding="utf-8"))
    except OSError:
        problem = "it is missing"
    except yaml.YAMLError as exc:
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        problem = f"it is not valid YAML ({first})"
    else:
        if not isinstance(data, dict):
            problem = "it is not a YAML mapping"
        elif not isinstance(data.get("id"), str) or not CHANGE_ID.match(data["id"]):
            problem = f"it has no valid Change id (id: {data.get('id')!r})"
        else:
            return None
    return human(
        "blocked",
        f"{ctx.rel}/change.yaml is broken: {problem}. Only the Core writes change.yaml; it was written by "
        "hand. The human restores it from version control, then `deltafuse next` resumes",
        errors=[f"{ctx.rel}/change.yaml: {problem}"],
    )


def _open_tests(ctx: Ctx) -> Outcome | None:
    """`workflow.tests` is what the Core builds every test run from (3.4 П3, section 3.1): a declared value
    that is wrong, or that lacks what this Change's route runs, is the human's to fix."""
    from deltafuse.core.config import config_section
    from deltafuse.core.test_runs import config_errors, missing_message, templates_of

    workflow = config_section(ctx.root, "workflow")
    raw = workflow.get("tests")
    if "test_commands" in workflow or "evidence_timeout" in workflow:
        # 3.4 П3 hard switch: the 3.3 keys are refused with the block for this product.
        from deltafuse.core.migrate_tests import removed_keys_message

        found = [removed_keys_message(workflow, ctx.root)]
        return human("blocked", found[0], errors=found)
    if raw is None:
        current = ctx.state.current
        if current is None or gate_index(current) < gate_index("decomposed"):
            return None  # nothing runs a test before the baseline at `decomposed`
        found = [missing_message(ctx.route)]
        return human("blocked", "the product declares no test templates: " + found[0], errors=found)
    found = config_errors(raw)
    templates = templates_of(raw)
    if not found and templates is not None:
        if ctx.route in ("docs", "ops") and not templates.check:
            found = [missing_message(ctx.route)]
        elif ctx.route == "code" and not templates.runs_tests:
            found = [missing_message("code")]
    if not found:
        return None
    return human("blocked", "the product's test templates (`workflow.tests` in .deltafuse/config.yaml) cannot be "
                 "used: " + "; ".join(found) + ". The human fixes them and commits", errors=found)


def _open_package(ctx: Ctx) -> Outcome | None:
    """3.4 П10 (section 2.9): a file of a Worker kind is the bytes its last record vouches for - its shape
    and links were checked when the Writer wrote it. A hand edit of a kind whose step is closed (a task
    widened after Decompose, SEC-04) is the human's: the Writer no longer takes that kind."""
    from deltafuse.core.fsm import hand_edit_message, hand_edited, package_errors
    from deltafuse.core.model import KINDS

    closed = [(tail, kind, why) for tail, kind, why in hand_edited(ctx.path, ctx.root, ctx.state.rows)
              if kind in KINDS and KINDS[kind].until in ctx.state.held]
    if closed:
        found = [hand_edit_message(ctx.rel, tail, kind, why).split(": rewrite it", 1)[0] for tail, kind, why in closed]
        return human("blocked", "; ".join(found) + " after its step closed: the Writer no longer takes it. The human "
                     "restores the file from version control, or allows the edit (`deltafuse decide <product-root> "
                     "--allow <path> --note \"<why>\"`)", errors=found)
    found = package_errors(ctx.path, ctx.state.rows)
    if not found:
        return None
    return errors_of(found, "rewrite the Change's artifacts through the Artifact Writer",
                     do=[_write(ctx, "<kind>"), _done(ctx)])


def _open_decisions(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.integrity import find_unresolved_decisions_for_change, list_proposed_decisions_for_change

    unresolved = find_unresolved_decisions_for_change(ctx.change_id, ctx.root)
    if not unresolved:
        return None
    choices: list[tuple[str, str, str | None]] = []
    for row in list_proposed_decisions_for_change(ctx.change_id, ctx.root):
        for verb, status in (("accept", "accepted"), ("reject", "rejected")):
            choices.append((f"{verb}:{row['id']}", f"{verb.capitalize()} {row['id']}: {row['title']}",
                            _decide(ctx, f'--decision {row["id"]} --status {status} --note "<the answer>"')))
    return human("decision", f"Change '{ctx.change_id}' waits for the human's answer to a Decision: "
                 + "; ".join(unresolved), choices, errors=unresolved)


def _open_decisions_recorded(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.integrity import find_unrecorded_terminal_decisions_for_change

    found = find_unrecorded_terminal_decisions_for_change(ctx.change_id, ctx.root)
    if not found:
        return None
    return human("blocked", "; ".join(found), errors=found)


def _open_issues(ctx: Ctx) -> Outcome | None:
    """`open.issues` (3.4 П5, section 2.7): the Worker raised an issue and no verdict of the human followed. The
    halt offers a return to the issue's step (and for a task: to Declare, or to Specify), cancelling the task,
    dismissing the issue, closing the Change."""
    row = ctx.state.issue
    if row is None:
        return None
    act = row.get("act") or {}
    task = act.get("task") if isinstance(act.get("task"), str) else None
    step = str(act.get("step") or "")
    note = str(act.get("note") or "").strip()
    seq = row.get("seq")
    where = f"{task} ({step.capitalize()})" if task else step.capitalize()
    choices: list[tuple[str, str, str | None]] = []
    if task:
        choices.append((f"return-declare:{task}", f"Return {task} to Declare",
                        _return(ctx, f'--to declare --task {task} --note "<why>"')))
        if step == "implement":
            choices.append((f"return-implement:{task}", f"Return {task} to Implement",
                            _return(ctx, f'--to implement --task {task} --note "<why>"')))
    elif step in RETURN_STEPS:
        choices.append((f"return-{step}", f"Return the Change to {step.capitalize()}",
                        _return(ctx, f'--to {step} --note "<why>"')))
    for back in ("decompose", "specify", "analyze"):
        if back != step and gate_index(STEP_GATE.get(step, "converged")) > gate_index(STEP_GATE[back]):
            choices.append((f"return-{back}", f"Return the Change to {back.capitalize()}",
                            _return(ctx, f'--to {back} --note "<why>"')))
    if task:
        choices.append((f"cancel:{task}", f"Cancel {task}", _decide(ctx, f'--task {task} --status cancelled --note "<why>"')))
    choices += [
        (f"dismiss:{seq}", "Dismiss the issue", _decide(ctx, f'--dismiss {seq} --note "<why>"')),
        ("close-rejected", "Close as rejected", _decide(ctx, '--close --status rejected --note "<why>"')),
    ]
    return human("blocked", f"The Worker raised an issue on {where}: {note}", choices, unit=task)


# --- the same proposal the human returned (3.4 П5, section 2.4) -----------------------------------------


def _changed(gate: str) -> Callable[[Ctx], Outcome | None]:
    """`<gate>.changed`: while a return of the human stands on this gate, the subject differs from what the human
    returned (`was`). One requirement per gate, from the subject table."""
    row = GATE_SUBJECT[gate]

    def check(ctx: Ctx) -> Outcome | None:
        back = standing_return(ctx, gate)
        if back is None:
            return None
        act = back.get("act") or {}
        task = act.get("task") if isinstance(act.get("task"), str) else None
        if not act.get("was") or subject_digest(ctx, row.step, task) != act["was"]:
            return None
        note = str(act.get("note") or "").strip()
        what = f"{row.digest_of} of {task}" if task else row.digest_of
        writes = {"intake": ["request"], "analyzed": ["routing", "slice"], "specified": ["spec-delta"],
                  "decomposed": ["task"]}.get(gate, [])
        envelope: dict[str, Any] = {}
        if gate == "analyzed":
            from deltafuse.core.analyze import _ROUTING_READ, _ROUTING_WRITE, _SLICE_READ, _SLICE_WRITE

            envelope = {"read": [*_ROUTING_READ, *_SLICE_READ, "docs/spec/**"],
                        "write": list(dict.fromkeys([*_ROUTING_WRITE, *_SLICE_WRITE]))}
        return errors_of(
            [f"Gate {gate}: {what} - the same as the human returned" + (f": {note}" if note else "")],
            f"This is the same as what the human returned{_who(back)}"
            + f". Change {row.writes}, or raise `deltafuse issue {ctx.rel} --note \"<why>\"` if there is nothing "
            "to change",
            unit=task, do=[*(_write(ctx, kind) for kind in writes), _done(ctx)], **envelope,
        )

    return check


# --- intake ------------------------------------------------------------------------------------


def _intake_request(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.model import request_claims

    if request_claims(ctx.path):
        return None
    return missing(
        "Write the request: every material statement of the sources one claim, each with its kind and text; "
        "the Core numbers them CR-001, CR-002, ... and writes request.md",
        do=[_write(ctx, "request"), _done(ctx)],
    )


def _intake_done(ctx: Ctx) -> Outcome | None:
    if ctx.state.bit("intake") is not None:
        return None
    return missing(
        "When every material statement of the request is a claim, say so: Intake closes",
        do=[_done(ctx)],
    )


# --- analyzed ----------------------------------------------------------------------------------


def _analyzed_routing(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import analyze_allowed_read, analyze_allowed_write

    if (ctx.path / "routing.yaml").is_file():
        return None
    return missing(
        "Route every claim of request.md to the capability that owns it (routing.yaml, from the request "
        "and docs/spec/_capabilities.yaml)",
        do=[_write(ctx, "routing"), _done(ctx)],
        read=analyze_allowed_read("routing"), write=analyze_allowed_write("routing"),
    )


def _analyzed_slices(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import (
        analyze_allowed_read,
        analyze_allowed_write,
        catalog_spec_refs,
        uncovered_primary_capabilities,
    )

    uncovered = uncovered_primary_capabilities(ctx.path)
    if not uncovered:
        return None
    cap = uncovered[0]
    refs = catalog_spec_refs(ctx.root, cap)
    return missing(
        f"Write the slice of {cap} (`artifact write --kind slice`, identity {cap}): the claims routed to it, in "
        "prose - its scope, the behaviour that stays, the risks" + (f"; its specification: {', '.join(refs)}" if refs else ""),
        unit=cap,
        do=[_write(ctx, "slice"), _done(ctx)],
        read=analyze_allowed_read("slice", refs), write=analyze_allowed_write("slice"),
    )


def name_family_warnings(ctx: Ctx) -> list[str]:
    """3.4 П10 (owner's decision on М2): the name-family heuristic warns the human at the spec gate, it no
    longer holds `analyzed` - a claim that adds a name to a family another capability specifies may be
    unrouted (bench case M04). Removed once a second product passes with the warning."""
    from deltafuse.core.analyze import unrouted_name_family_errors

    return [e.replace("Gate analyzed: ", "", 1) for e in unrouted_name_family_errors(ctx.path, ctx.root)]


def _analyzed_draft_code(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _uncharacterized_draft_errors

    return errors_of(_uncharacterized_draft_errors(ctx.path, ctx.root))


def _analyzed_coverage(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import CoverageError, build_coverage_document

    try:
        build_coverage_document(ctx.path)
    except (CoverageError, OSError) as ex:
        return errors_of([f"Gate analyzed: coverage cannot be derived: {ex}"])
    return None


# --- specified ---------------------------------------------------------------------------------


def expectation_claims(ctx: Ctx) -> dict[str, str]:
    """Claim id -> text of every claim of the request whose kind is `expectation`: what must become true."""
    from deltafuse.core.model import request_claim_rows

    return ctx.cached("expectations", lambda: {
        cid: str(row.get("text") or "").strip() for cid, row in request_claim_rows(ctx.path).items()
        if row.get("kind") == "expectation"})


def spec_verdict_needed(ctx: Ctx) -> bool:
    """Whether Specify asks the human (3.4 П4, question 1 with the lead's amendment): the Change's difference to
    the specification is not empty - or is not known - or it is empty while a claim of the request expects a new
    behaviour (a feature whose specification nobody wrote), or (3.4 П5, A-10) the human's return to Specify
    stands: the human's lever on a Change whose behaviour no requirement describes. The label `intent` is not
    read."""
    diff = ctx.difference
    return (diff is None or bool(diff) or bool(expectation_claims(ctx))
            or standing_return(ctx, "specified") is not None)


def spec_covers(ctx: Ctx) -> dict[str, Any]:
    """What the human accepts at the `spec` halt (3.4 П5, section 2.8, E7): each section of the difference with
    `added`, `modified` or `removed`, and each section the delta and the slices cite with its digest - the data
    the acceptance records (`delta`, `spec_sections`)."""
    from deltafuse.core.spec_acceptance import base_sections, cited_spec_refs, section_digests

    diff = ctx.difference or {}
    base = base_sections(ctx.path, ctx.root) or {}
    kinds = {ref: "removed" if digest == "removed" else ("modified" if ref in base else "added")
             for ref, digest in sorted(diff.items())}
    return {"difference": kinds, "cited": section_digests(ctx.root, cited_spec_refs(ctx.path, diff))}


def _specified_slice(ctx: Ctx) -> Outcome | None:
    """Specify is a step of every Change (3.4 П4): only the Worker knows whether a slice changes its
    requirements; one that changes none writes nothing and says `done`."""
    from deltafuse.core.analyze import load_slice_records
    from deltafuse.core.model import request_claim_rows, slice_claims
    from deltafuse.core.specify import _SLICE_READ, _SLICE_WRITE, _unique_files, slice_spec_refs

    rows = request_claim_rows(ctx.path)
    for record in load_slice_records(ctx.path):
        if ctx.state.bit("specify", record.slice_id) is not None:
            continue
        refs = slice_spec_refs(record, ctx.root)
        files = _unique_files(refs)
        claims = "; ".join(f"{cid} ({(rows.get(cid) or {}).get('kind') or '?'}: {(rows.get(cid) or {}).get('text') or ''})"
                           for cid in slice_claims(ctx.path, record.slice_id))
        return missing(
            f"Specify {record.slice_id}: write the requirements its claims change into "
            f"{', '.join(files) or 'the specification files it cites'}, then its prose in spec-delta.md "
            f"(identity {record.slice_id}): what changes and why. If its requirements stand as they are, write "
            "nothing and say `done`. The Core computes the difference itself"
            + (f". Its claims: {claims}" if claims else ""),
            unit=record.slice_id,
            do=[_write(ctx, "spec-delta"), _done(ctx)],
            read=[*_SLICE_READ, *files], write=[*_SLICE_WRITE, *files],
        )
    return None


def _specified_delta(ctx: Ctx) -> Outcome | None:
    """The machine checks of Specify: the catalogue; with a difference, its sections in the slices' files and
    each slice's prose in spec-delta.md (3.4 П4: a Change whose requirements stand cites nothing more)."""
    from deltafuse.core.fsm import _validate_specified_live_spec
    from deltafuse.core.schemas import SchemaRegistry
    from deltafuse.core.specify import _CLOSE_READ, _CLOSE_WRITE

    found: list[str] = []
    if ctx.difference and not ctx.delta.is_file():
        found.append("Gate specified: spec-delta.md is missing: the Change changes the specification, so each "
                     "slice says in its prose what changes and why")
    found += _validate_specified_live_spec(ctx.path, ctx.root, ctx.difference, SchemaRegistry())
    return errors_of(found, "fix the specification delta", do=[_write(ctx, "spec-delta"), _done(ctx)],
                     read=list(_CLOSE_READ), write=list(_CLOSE_WRITE))


def standing_acceptance(ctx: Ctx) -> dict[str, Any] | None:
    """The human's standing `--spec accepted` verdict, whatever spec-delta.md holds now, or None."""
    row = ctx.state.spec_verdict()
    if row is None or (row.get("act") or {}).get("decision") != "accepted" or not receipts.intact(row):
        return None
    return row


def accepted_verdict(ctx: Ctx) -> dict[str, Any] | None:
    """The standing `--spec accepted` verdict on spec-delta.md as it is on disk (absent, when the verdict was
    given on none), or None."""
    row = standing_acceptance(ctx)
    if row is None or (row.get("paths") or {}).get(ctx.delta_rel) != receipts.file_digest(ctx.delta):
        return None
    return row


def _specified_verdict(ctx: Ctx) -> Outcome | None:
    if not spec_verdict_needed(ctx) or accepted_verdict(ctx) is not None:
        return None
    if ctx.difference == {}:
        # The lead's amendment to П4 question 1: nothing to read in the specification, yet the request
        # expects a new behaviour (or the human returned the Change to Specify) - the human says the requirements
        # stand, or sends the Change back.
        expected = "; ".join(f"{cid} ({text})" if text else cid for cid, text in expectation_claims(ctx).items())
        why = (f"its request expects a new behaviour - claims of kind expectation: {expected}" if expected
               else "the human returned it to Specify")
        outcome = human(
            "spec",
            f"The specification of {ctx.change_id} waits for the human's verdict: it is unchanged, yet {why}. The "
            "human accepts that the requirements do not change, or returns the Change to Specify to write them",
            [(f"accept-spec:{ctx.change_id}", f"Accept: the requirements of {ctx.change_id} do not change",
              _decide(ctx, "--spec --status accepted")),
             ("return-specify", f"Return {ctx.change_id} to Specify",
              _return(ctx, '--to specify --note "<the requirements to write>"'))],
        )
        outcome.covers = spec_covers(ctx)
        return outcome
    rows: list[tuple[str, str, str | None]] = [
        (f"accept-spec:{ctx.change_id}", f"Accept specification for {ctx.change_id}",
         _decide(ctx, "--spec --status accepted")),
        ("return-specify", f"Return the specification of {ctx.change_id} to Specify",
         _return(ctx, '--to specify --note "<what to change>"')),
    ]
    warned = name_family_warnings(ctx)
    covers = spec_covers(ctx)
    named = ", ".join(f"{ref} ({kind})" for ref, kind in covers["difference"].items())
    outcome = human("spec", f"The specification of {ctx.change_id} waits for the human's verdict: spec-delta.md "
                    f"and the sections it changes - {named or 'none'}" + "".join(f". Possibly unrouted: {w}"
                                                                                for w in warned), rows)
    outcome.covers = covers
    return outcome


def _specified_drafts(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _draft_capability_errors

    found = _draft_capability_errors("specified", ctx.path, ctx.root)
    if not found:
        return None
    return human("blocked", "; ".join(found), errors=found)


# --- the specification every later gate stands on ----------------------------------------------


def specification_errors(ctx: Ctx, gate: str) -> list[str]:
    """One rule after `specified`, with no label (3.4 П4): a standing verdict - the text the human accepted
    is the disk's (R3); no verdict - the Change's difference to the specification is empty (df-gates #1,
    FL-1)."""
    from deltafuse.core.fsm import _accepted_text_errors, _unaccepted_spec_tree_errors

    verdict = standing_acceptance(ctx)
    if verdict is None:
        return _unaccepted_spec_tree_errors(gate, ctx.difference, ctx.root, ctx.path)
    found = _accepted_text_errors(gate, ctx.root, verdict, ctx.path, ctx.difference)
    if accepted_verdict(ctx) is None:
        found.insert(0, f"Gate {gate}: spec-delta.md was edited after the human accepted the specification "
                        "(`deltafuse decide <change-dir> --spec --status accepted`); a Change goes on only with "
                        "the specification the human accepted: restore it")
    return found


def _spec_requirement(gate: str) -> Callable[[Ctx], Outcome | None]:
    def check(ctx: Ctx) -> Outcome | None:
        return errors_of(specification_errors(ctx, gate), "restore the specification text the human accepted")

    return check


# --- decomposed --------------------------------------------------------------------------------


def _decomposed_tasks(ctx: Ctx) -> Outcome | None:
    if not ctx.tasks:
        return missing("Decompose the slices into tasks, each one result with its tests",
                       do=[_write(ctx, "task"), _done(ctx)])
    covered = {
        meta.get("slice") for tid, (_, meta) in ctx.tasks.items() if ctx.task_state(tid) != "cancelled"
    }
    for sid, _ in ctx.slices:
        if sid not in covered:
            return missing(f"{sid} has no task: give it one", unit=sid, do=[_write(ctx, "task"), _done(ctx)])
    return None


def delivering_tasks(ctx: Ctx) -> dict[str, list[str]]:
    """Section -> the live tasks with `requirement_delta: changes` that cite it (3.4 П5, section 2.9)."""
    out: dict[str, list[str]] = {}
    for tid, (_, meta) in ctx.tasks.items():
        if ctx.task_state(tid) in ("cancelled", "superseded"):
            continue
        if str(meta.get("requirement_delta") or "").strip().lower() != "changes":
            continue
        for ref in meta.get("spec_refs") or []:
            out.setdefault(str(ref), []).append(tid)
    return out


def _decomposed_delta(ctx: Ctx) -> Outcome | None:
    """`decomposed.delta` (3.4 П5, section 2.9, A-12): the unit of coverage is a section of the Change's difference,
    a fact of the Core - each section the Change adds or modifies is cited by a live task that delivers it
    (`requirement_delta: changes`); a removed section needs no task. Not a claim: claims are the Worker's prose."""
    diff = ctx.difference or {}
    cited = delivering_tasks(ctx)
    uncovered = [ref for ref, digest in sorted(diff.items()) if digest != "removed" and ref not in cited]
    if not uncovered:
        return None
    return errors_of(
        [f"Gate decomposed: the Change adds or modifies {ref}, and no live task with `requirement_delta: changes` "
         "cites it" for ref in uncovered],
        "give each section the Change adds or modifies a task that delivers it: its `spec_refs` name the section, "
        "`requirement_delta: changes`",
        do=[_write(ctx, "task"), _done(ctx)],
    )


def write_set_now(ctx: Ctx) -> dict[str, Any]:
    """The write set the tasks and records give now (core/writeset.py): what `decomposed` records."""
    from deltafuse.core import writeset

    return ctx.cached("write_set", lambda: writeset.compute(ctx.path, held=ctx.state.held))


def _decomposed_bounds(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.writeset import task_envelope_errors, unreachable_green_errors

    found = task_envelope_errors(ctx.path) + [f"Gate decomposed: {e}" for e in unreachable_green_errors(ctx.path)]
    return errors_of(found, "fix the tasks' paths", do=[_write(ctx, "task"), _done(ctx)])


def _decomposed_ownership(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.writeset import ownership_errors

    found = [f"Gate decomposed: {e}" for e in ownership_errors(ctx.path, write_set_now(ctx))]
    return errors_of(found, "narrow the tasks' allowed_paths to the code of the capabilities this Change routes "
                     "as primary", do=[_write(ctx, "task"), _done(ctx)])


def _decomposed_done(ctx: Ctx) -> Outcome | None:
    if ctx.state.bit("decompose") is not None:
        return None
    return missing("When every requirement of the accepted specification has a task, say so: Decompose closes",
                   do=[_done(ctx)])


def plan_verdict(ctx: Ctx) -> dict[str, Any] | None:
    """The human's standing word on the plan: the latest `--plan` verdict no later verdict voided."""
    return ctx.state.verdict_on("plan")


def _plan_lines(ws: dict[str, Any]) -> str:
    def named(key: str) -> str:
        rows = [str(p) for p in ws.get(key) or []]
        return ", ".join(rows) if rows else "none"

    existing = (f"; tests there before the Change that a task changes: {named('existing_tests')}"
                if ws.get("existing_tests") else "")
    return (f"paths: {named('paths')}; without an owning capability: {named('unowned')}; tests under: "
            f"{named('tests')}; specification: {named('spec')}" + existing)


def _plan_tasks(ctx: Ctx) -> str:
    rows = [f"{tid} ({meta.get('requirement_delta') or '?'}: {', '.join(str(r) for r in meta.get('spec_refs') or [])})"
            for tid, (_, meta) in ctx.tasks.items() if ctx.task_state(tid) != "cancelled"]
    return "; tasks: " + "; ".join(rows) if rows else ""


def _decomposed_plan(ctx: Ctx) -> Outcome | None:
    """`decomposed.plan` (М7): with `plan` in `workflow.human_gates` - or (3.4 П5, A-3) when a task names a test the
    Change found (`existing_tests`) - the human accepted this very set."""
    from deltafuse.core.config import load_human_gates

    ws = write_set_now(ctx)
    if "plan" not in load_human_gates(ctx.root) and not ws.get("existing_tests"):
        return None
    row = plan_verdict(ctx)
    act = (row or {}).get("act") or {}
    if act.get("decision") == "accepted" and act.get("write_set_digest") == ws.get("digest"):
        return None
    again = " (the set changed after the human accepted it)" if act.get("decision") == "accepted" else ""
    return human(
        "plan",
        f"The plan of {ctx.change_id} waits for the human's verdict{again}: what the Change may change - "
        + _plan_lines(ws) + _plan_tasks(ctx),
        [
            (f"accept-plan:{ctx.change_id}", f"Accept the plan of {ctx.change_id}",
             _decide(ctx, '--plan --status accepted --note "<why>"')),
            ("return-decompose", f"Return the plan of {ctx.change_id} to Decompose",
             _return(ctx, '--to decompose --note "<what to change>"')),
        ],
    )


def _decomposed_baseline(ctx: Ctx) -> Outcome | None:
    """3.4 П3 section 6: the whole suite on the tree Decompose leaves, before any test of the Change - the
    "before" of a `preserves` task (its manifest is the gate's, 3.4 П4), the Change's timeouts, and a suite red
    before the Change stops it."""
    from deltafuse.core.test_runs import suite_failures

    if ctx.route != "code" or _runner(ctx) is None:
        return None
    record, waiting = _suite_outcome(
        ctx, role="baseline",
        instruction="The Core runs the whole suite on the tree before Declare (the baseline); the next `done` runs "
        "it - on a large build that takes minutes")
    if waiting is not None:
        return waiting
    found = suite_failures(record)
    if not found:
        return None
    return human(
        "blocked",
        f"Change {ctx.change_id}: the suite is red before the Change - its baseline run did not pass. The human "
        "repairs the product outside this Change (or the flaky test), then runs the suite again",
        [("rerun-suite", "Run the suite again", f"deltafuse evidence {ctx.rel} --phase suite"),
         ("close-rejected", "Close as rejected", _decide(ctx, '--close --status rejected --note "<why>"'))],
        errors=found,
    )


# --- declared ----------------------------------------------------------------------------------


def _declared_live(ctx: Ctx) -> Outcome | None:
    if not ctx.tasks or ctx.live_tasks():
        return None
    closed = ", ".join(f"{tid} {ctx.task_state(tid)}" for tid in ctx.tasks)
    return human(
        "blocked",
        f"Change {ctx.change_id}: every task is closed ({closed}), so nothing is left to implement and the Change "
        "cannot converge. The human closes it",
        [
            ("close-not-reproduced", "Close as not reproduced",
             _decide(ctx, '--close --status not-reproduced --note "<the behaviour already exists>"')),
            ("close-rejected", "Close as rejected", _decide(ctx, '--close --status rejected --note "<why>"')),
            ("close-superseded", "Close as superseded",
             _decide(ctx, '--close --status superseded --note "<CHG-NNN that did the work>"')),
        ],
    )


def _declared_contradiction(ctx: Ctx) -> Outcome | None:
    for tid, (_, meta) in ctx.tasks.items():
        if ctx.task_state(tid) in ("cancelled", "superseded"):
            continue
        red = ctx.record("red", tid)
        if red is None or red.get("result") != "already-green":
            continue
        return human(
            "blocked",
            f"Task {tid}: its Red is already-green, yet it promises requirement_delta "
            f"'{meta.get('requirement_delta')}'. The human decides: cancel it if the behaviour already exists, "
            f"or delete {ctx.rel}/evidence/red/{tid}.yaml and have it declared again",
            [(f"cancel:{tid}", f"Cancel {tid}", _decide(ctx, f'--task {tid} --status cancelled --note "<why>"'))],
            unit=tid,
        )
    return None


def _declare_instruction(ctx: Ctx, tid: str) -> str:
    title = (ctx.tasks.get(tid) or (None, {}))[1].get("title")
    named = f"{tid} ({title.strip()})" if isinstance(title, str) and title.strip() else tid
    return (f"Declare {named}: write the test that shows the missing behaviour and record Red against the "
            "unchanged product")


def _select_run(ctx: Ctx, phase: str, tid: str) -> dict[str, Any] | None:
    """The run `deltafuse evidence --phase <phase> --task <tid>` will start (`next --json` `run`, B-11)."""
    from deltafuse.core.test_runs import TestRunError, select_description

    templates = _runner(ctx)
    if templates is None or ctx.route != "code":
        return None
    try:
        return select_description(ctx.root, ctx.path, templates, phase, tid)
    except (TestRunError, OSError, ValueError):
        return None


def _declared_red(ctx: Ctx) -> Outcome | None:
    for tid in ctx.tasks:
        if ctx.task_state(tid) in ("cancelled", "superseded") or is_preserves(ctx, tid):
            continue
        do = [_evidence(ctx, "red", tid), _done(ctx)]
        if ctx.record("red", tid) is None:
            return missing(_declare_instruction(ctx, tid), unit=tid, do=do, task_path=ctx.task_rel(tid),
                           run=_select_run(ctx, "red", tid))
        found = _red_errors(ctx, tid)
        if found:
            return errors_of(found, _declare_instruction(ctx, tid), unit=tid, do=do, task_path=ctx.task_rel(tid),
                             run=_select_run(ctx, "red", tid))
    return None


# --- implemented -------------------------------------------------------------------------------


def _implement_tasks(ctx: Ctx) -> list[str]:
    """The tasks Implement turns green: not closed, and not `preserves` (no Red, 3.4 П4)."""
    return [tid for tid in ctx.tasks
            if ctx.task_state(tid) not in ("cancelled", "superseded") and not is_preserves(ctx, tid)]


def _implement_do(ctx: Ctx, tid: str) -> list[str]:
    return [_evidence(ctx, "green", tid), _done(ctx)]


def _implemented_green(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import green_record_errors

    nothing_left = _declared_live(ctx)  # E6: a task closed after Declare leaves nothing to implement
    if nothing_left is not None:
        return nothing_left

    for tid in _implement_tasks(ctx):
        record = ctx.record("green", tid)
        instruction = f"Implement {tid}: change the product until the tests Red froze pass, and record Green"
        if record is None:
            return missing(instruction, unit=tid, do=_implement_do(ctx, tid), task_path=ctx.task_rel(tid),
                           run=_select_run(ctx, "green", tid))
        label = f"green evidence '{tid}.yaml'"
        found = [f"Gate implemented: {e}" for e in green_record_errors(
            ctx.path / "evidence" / "red" / f"{tid}.yaml", ctx.path / "evidence" / "green" / f"{tid}.yaml",
            ctx.root, route=ctx.route, label=label)]
        if found:
            return errors_of(found, instruction, unit=tid, do=_implement_do(ctx, tid), task_path=ctx.task_rel(tid),
                             run=_select_run(ctx, "green", tid))
    return None


def _implemented_preserves(ctx: Ctx) -> Outcome | None:
    """3.4 П4 (section 2.4): a task with `requirement_delta: preserves` changed the product under its allowed_paths
    since the `decomposed` gate's manifest, and the tests the Change found stand (`kept_tests_errors`). Its
    "before" is `decomposed.baseline`, its "after" `implemented.suite` - the whole suite, run by `done`."""
    from deltafuse.core.test_runs import run_description

    for tid, (_, meta) in ctx.tasks.items():
        if meta.get("requirement_delta") != "preserves" or ctx.task_state(tid) == "cancelled":
            continue
        found = _preserves_errors(ctx, tid)
        if not found:
            continue
        instruction = (f"Implement {tid}: change the product under its allowed_paths, keep every test as it is; "
                       "`done` runs the whole suite")
        templates = _runner(ctx)
        run = run_description(ctx.root, ctx.path, templates) if templates is not None and ctx.route == "code" else None
        wrong = [e for e in found if "changed no product file" not in e]
        if wrong:
            return errors_of(found, instruction, unit=tid, do=[_done(ctx)], task_path=ctx.task_rel(tid), run=run)
        return missing(instruction, unit=tid, do=[_done(ctx)], task_path=ctx.task_rel(tid), run=run)
    return None


def _core_requirement(ctx: Ctx) -> Outcome | None:
    return None  # the Core does it when it records the gate


def frozen_test_errors(ctx: Ctx, record: dict[str, Any]) -> list[str]:
    """Every frozen test of a live task is in the suite's report and passed: a deleted test does not
    pass by being absent (`change_test_ids`, now on the suite record)."""
    from deltafuse.core.fsm import change_test_ids

    passed = {str(t) for t in ((record.get("tests") or {}).get("passed") or [])}
    missing_ids = sorted(change_test_ids(ctx.path) - passed)
    if not missing_ids:
        return []
    return [f"the suite run did not pass {len(missing_ids)} test(s) this Change's Red records froze: "
            f"{missing_ids[:5]} - a frozen test must be in the report and pass"]


def _suite_requirement(ctx: Ctx, gate: str) -> Outcome | None:
    from deltafuse.core.test_runs import base_tests_errors, kept_tests_errors, lagging_reds, suite_failures

    if ctx.route != "code" or _runner(ctx) is None:
        return None
    # 3.4 П5 (section 2.10, A-3): the tests the Change found are frozen; judged before the suite runs.
    kept = kept_tests_errors(ctx.path, ctx.root)
    if kept:
        return errors_of([f"Gate {gate}: {e}" for e in kept], "restore the tests the Change found as the baseline "
                         "froze them, then `done` runs the whole suite", do=[_done(ctx)])
    record, waiting = _suite_outcome(
        ctx, role="run",
        instruction=f"The Core runs the whole suite on the current tree for the gate '{gate}'; the next `done` runs "
        "it (one run per tree - minutes on a large build)")
    if waiting is not None:
        return waiting
    found = suite_failures(record)
    # Only this Change's own lagging Reds keep its gate open; another live Change's are its gates' (3.4 П2+П3).
    own = lagging_reds(ctx.path, ctx.root)
    expected = [str(t) for t in record.get("expected") or [] if str(t) in own]
    if expected:
        found.append(f"the suite on this tree ran while {expected[:5]} still failed as Red tests of tasks without a "
                     f"Green; record those Greens, or run the suite again (`deltafuse evidence {ctx.rel} --phase "
                     "suite`)")
    found += frozen_test_errors(ctx, record)
    found += base_tests_errors(ctx.path, ctx.root, record, str(_runner(ctx).kind))
    return errors_of(found, "The whole suite did not pass on the current tree: fix the tests it names (the product, or "
                     "a test this Change broke), then `done` runs it again on the new tree", do=[_done(ctx)])


def _implemented_suite(ctx: Ctx) -> Outcome | None:
    return _suite_requirement(ctx, "implemented")


def _converged_suite(ctx: Ctx) -> Outcome | None:
    return _suite_requirement(ctx, "converged")
# --- every gate: the write leash (3.4 П2) ---------------------------------------------------------


def scope_facts(ctx: Ctx) -> dict[str, Any] | None:
    """The scope of the working tree against the write sets (core/leash_run.py), computed once; None
    when `workflow.leash` is off."""
    from deltafuse.core.leash_run import scope_at_gate

    return ctx.cached("scope", lambda: scope_at_gate(ctx.path, ctx.root))


def phase_facts(ctx: Ctx, gate: str) -> dict[str, Any] | None:
    """The phase of the step that ends at ``gate``: what changed since the step began, among the
    Change's own paths (core/writeset.py, section 6), computed once; None when the leash is off."""
    from deltafuse.core.leash import load_baseline, verdict_leash_mode
    from deltafuse.core.writeset import phase_errors

    def make() -> dict[str, Any] | None:
        mode = verdict_leash_mode(ctx.root, base="HEAD", head=None)
        if mode == "off":
            return None
        found = phase_errors(ctx.path, gate, rows=ctx.state.rows, held=ctx.state.held,
                             baseline=load_baseline(ctx.root))
        return {"mode": mode, "violations": found}

    return ctx.cached(f"phase:{gate}", make)


def _phase(gate: str) -> Callable[[Ctx], Outcome | None]:
    def check(ctx: Ctx) -> Outcome | None:
        """`<gate>.phase`: the step wrote only what it writes (section 6.1); no git."""
        facts = phase_facts(ctx, gate)
        if facts is None or facts["mode"] != "enforce" or not facts["violations"]:
            return None
        return errors_of(list(facts["violations"]),
                         f"restore each path named - the {GATE_STEP[gate]} step does not write it - or have the "
                         "human allow it", do=[_done(ctx)])

    return check


def _scope(ctx: Ctx) -> Outcome | None:
    """`<gate>.scope`: every changed path of the tree is in the write set of a Change that acted, or
    vouched for by a record of the Core (an allowance among them). `advisory` reports, `enforce`
    refuses; the gate record keeps what advisory found (`act.leash`)."""
    facts = scope_facts(ctx)
    if facts is None or facts["mode"] != "enforce" or not facts["violations"]:
        return None
    return errors_of(
        list(facts["violations"]),
        "restore each path named (with its content as it was), or have the human allow it "
        "(`deltafuse decide <product-root> --allow <path> --note \"<why>\"`)",
        do=[_done(ctx)],
    )


def _leash_requirements(gate: str) -> tuple[Requirement, ...]:
    """The write leash's requirements, last of every gate (3.4 П2, section 6.2): judged once every other
    requirement holds, which is the moment the gate is recorded."""
    return (
        _r(f"{gate}.phase", gate, "worker", None, f"the {GATE_STEP[gate]} step changed only what it writes",
           _phase(gate)),
        _r(f"{gate}.scope", gate, "worker", None, "every changed path is in a write set of this diff, or allowed",
           _scope),
    )


LEASH_REQUIREMENTS = (".phase", ".scope")


# --- converged ---------------------------------------------------------------------------------


def _converged_done(ctx: Ctx) -> Outcome | None:
    """`converged.done` (3.4 П5, section 2.5, owner's decision 6): Verify is the Worker's step - it reads the Core's
    summary (coverage.yaml) and raises an issue for what is wrong, or says `done`. No prose of the Worker is read:
    `converged` holds on the Core's facts (the earlier gates on the current manifest, the whole suite, no open
    issue, no draft capability)."""
    if ctx.state.bit("verify") is not None:
        return None
    return missing(
        f"Verify {ctx.change_id}: read coverage.yaml - each claim, its slice and tasks, each task's evidence as the "
        f"Core judged it, the sections of the difference. If something is wrong, raise it with `deltafuse issue "
        f"{ctx.rel} --note \"<what is wrong>\"`; else say `done`: the Core records `converged` and archives the Change",
        do=[_done(ctx)],
    )


def _converged_drafts(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _draft_capability_errors

    found = _draft_capability_errors("converged", ctx.path, ctx.root)
    if not found:
        return None
    return human("blocked", "; ".join(found), errors=found)


# --- the table ---------------------------------------------------------------------------------


def _r(rid: str, gate: str | None, owner: str, unit: str | None, fact: str,
       check: Callable[[Ctx], Outcome | None], *, bit: bool = False) -> Requirement:
    return Requirement(rid, gate, owner, unit, fact, check, bit)


PREFIX: tuple[Requirement, ...] = (
    _r("open.pin", None, "human", None, "the lock pins this Core", _open_pin),
    _r("open.legacy", None, "human", None, "no 3.3 journals", _open_legacy),
    _r("open.chain", None, "human", None, "the Change's journal is intact", _open_chain),
    _r("open.change", None, "human", None, "change.yaml reads, with a valid id", _open_change),
    _r("open.tests", None, "human", None, "`workflow.tests` can build this route's runs", _open_tests),
    _r("open.issues", None, "human", None, "no issue of the Worker the human has not answered", _open_issues),
    _r("open.package", None, "worker", None, "Worker files are their last record's bytes", _open_package),
    _r("open.decisions", None, "human", None, "no proposed Decision of this Change", _open_decisions),
    _r("open.decisions_recorded", None, "human", None, "every decided Decision has its `decide` record",
       _open_decisions_recorded),
)

TABLE: dict[str, tuple[Requirement, ...]] = {
    "intake": (
        _r("intake.request", "intake", "worker", None, "request.md holds claims", _intake_request),
        _r("intake.changed", "intake", "worker", None, "the claims differ from what the human returned",
           _changed("intake")),
        _r("intake.done", "intake", "worker", None, "`done` of Intake", _intake_done, bit=True),
    ) + _leash_requirements("intake"),
    "analyzed": (
        _r("analyzed.routing", "analyzed", "worker", None, "routing.yaml", _analyzed_routing),
        _r("analyzed.slices", "analyzed", "worker", "capability", "a slice per primary capability", _analyzed_slices),
        _r("analyzed.draft_code", "analyzed", "worker", None, "no draft capability over code", _analyzed_draft_code),
        _r("analyzed.changed", "analyzed", "worker", None, "routing and slices differ from what the human returned",
           _changed("analyzed")),
        _r("analyzed.coverage", "analyzed", "core", None, "coverage derives", _analyzed_coverage),
    ) + _leash_requirements("analyzed"),
    "specified": (
        _r("specified.slice", "specified", "worker", "slice", "`done` of each slice's Specify", _specified_slice,
           bit=True),
        _r("specified.delta", "specified", "worker", None, "the spec delta passes the machine checks", _specified_delta),
        _r("specified.changed", "specified", "worker", None, "the difference and the prose differ from what the "
           "human returned", _changed("specified")),
        _r("specified.verdict", "specified", "human", None, "with a difference, or an expectation and none: the "
           "human accepted this specification", _specified_verdict),
        _r("specified.drafts", "specified", "human", None, "the routed capabilities are active", _specified_drafts),
    ) + _leash_requirements("specified"),
    "decomposed": (
        _r("decomposed.tasks", "decomposed", "worker", None, "a task for every slice", _decomposed_tasks),
        _r("decomposed.delta", "decomposed", "worker", None, "every section the Change adds or modifies has a live "
           "`changes` task", _decomposed_delta),
        _r("decomposed.spec", "decomposed", "worker", None, "the accepted specification stands",
           _spec_requirement("decomposed")),
        _r("decomposed.bounds", "decomposed", "worker", None, "the tasks' paths inside their slices' bounds",
           _decomposed_bounds),
        _r("decomposed.ownership", "decomposed", "worker", None, "the tasks' paths in the primary capabilities' code",
           _decomposed_ownership),
        _r("decomposed.changed", "decomposed", "worker", None, "the write set differs from what the human returned",
           _changed("decomposed")),
        _r("decomposed.done", "decomposed", "worker", None, "`done` of Decompose", _decomposed_done, bit=True),
        _r("decomposed.plan", "decomposed", "human", None, "the human accepted this write set (`plan` in "
           "workflow.human_gates, or a task names a test the Change found)", _decomposed_plan),
        _r("decomposed.baseline", "decomposed", "core", None, "the suite on the gate's tree, nothing unexpected",
           _decomposed_baseline),
    ) + _leash_requirements("decomposed"),
    "declared": (
        _r("declared.live", "declared", "human", None, "a live task", _declared_live),
        _r("declared.contradiction", "declared", "human", "task", "no already-green Red against a delta",
           _declared_contradiction),
        _r("declared.red", "declared", "worker", "task", "an authentic Red per task", _declared_red),
        _r("declared.changed", "declared", "worker", "task", "a returned task's oracle differs from what the human "
           "returned", _changed("declared")),
        _r("declared.spec", "declared", "worker", None, "the accepted specification stands",
           _spec_requirement("declared")),
    ) + _leash_requirements("declared"),
    "implemented": (
        _r("implemented.green", "implemented", "worker", "task", "an authentic Green per task", _implemented_green),
        _r("implemented.preserves", "implemented", "worker", "task", "a `preserves` task changed the product, the "
           "tests stand", _implemented_preserves),
        _r("implemented.changed", "implemented", "worker", "task", "a returned task's product files differ from "
           "what the human returned", _changed("implemented")),
        _r("implemented.spec", "implemented", "worker", None, "the accepted specification stands",
           _spec_requirement("implemented")),
        _r("implemented.suite", "implemented", "core", None,
           "the suite on the current tree passes; every frozen test passed; the tests the Change found stand",
           _implemented_suite),
        _r("implemented.coverage", "implemented", "core", None, "coverage.yaml with the evidence summary",
           _core_requirement),
    ) + _leash_requirements("implemented"),
    "converged": (
        _r("converged.done", "converged", "worker", None, "`done` of Verify: the Worker read the Core's summary",
           _converged_done, bit=True),
        _r("converged.drafts", "converged", "human", None, "no draft capability", _converged_drafts),
        _r("converged.spec", "converged", "worker", None, "the accepted specification stands",
           _spec_requirement("converged")),
        _r("converged.suite", "converged", "core", None, "the suite on the gate's tree passes; the tests the Change "
           "found stand", _converged_suite),
        _r("converged.trace", "converged", "core", None, "the trace warnings are written", _core_requirement),
    ) + _leash_requirements("converged"),
}


def requirements(gate: str | None = None) -> tuple[Requirement, ...]:
    """The prefix and one gate's requirements, or every requirement of the table."""
    if gate is None:
        return PREFIX + tuple(r for g in GATES for r in TABLE[g])
    return PREFIX + TABLE[gate]


# --- evaluation --------------------------------------------------------------------------------


@dataclass
class Answer:
    requirement: Requirement
    outcome: Outcome | None

    @property
    def ok(self) -> bool:
        return self.outcome is None

    @property
    def id(self) -> str:
        return self.requirement.id

    @property
    def owner(self) -> str:
        return self.requirement.owner


def _answer(req: Requirement, ctx: Ctx) -> Answer:
    outcome = req.check(ctx)
    if outcome is not None and req.gate is not None and outcome.state != "human":
        note = standing_note(ctx, req.gate)
        if note and note.lstrip(". ") not in outcome.instruction:
            outcome.instruction = outcome.instruction.rstrip(".") + note
    return Answer(req, outcome)


def _judged(ctx: Ctx) -> Any:
    from deltafuse.core.config import human_settings_as_committed

    return human_settings_as_committed(ctx.root)


def first_unmet(ctx: Ctx, gate: str | None = None) -> Answer | None:
    """The first requirement of the prefix and of ``gate`` (the current one) that does not hold."""
    gate = gate or ctx.state.current
    with _judged(ctx):
        for req in PREFIX:
            answer = _answer(req, ctx)
            if not answer.ok:
                return answer
        if gate is None:
            return None
        for req in TABLE[gate]:
            answer = _answer(req, ctx)
            if not answer.ok:
                return answer
    return None


def gate_answers(ctx: Ctx, gate: str, *, prefix: bool = True) -> list[Answer]:
    """Every requirement of a gate (with the prefix) and its answer: `next --explain`, read only."""
    with _judged(ctx):
        return [_answer(req, ctx) for req in (requirements(gate) if prefix else TABLE[gate])]


def gate_errors(change_dir: Path | str, gate: str) -> list[str]:
    """What stands between a gate and its record, as messages: every unmet requirement of the prefix
    and the gate, the errors it found or what it waits for."""
    if gate not in GATES:
        return [f"unknown gate '{gate}'; expected one of {list(GATES)}"]
    ctx = Ctx(change_dir)
    out: list[str] = []
    for answer in gate_answers(ctx, gate):
        if answer.ok:
            continue
        outcome = answer.outcome
        assert outcome is not None
        if outcome.errors:
            out.extend(outcome.errors)
        else:
            out.append(f"{answer.id}: {outcome.instruction}")
    return out


def check_gate(change_dir: Path | str, gate: str, *, human: bool = True) -> list[str]:
    """What stands between a gate and its record (the old `check-gate`'s question), from the table:
    every unmet requirement but the step's own bit; ``human=False`` leaves out what only the human
    supplies (the spec delta is checked before it is put in front of the human)."""
    gate = str(gate).lower()
    if gate not in GATES:
        return [f"unknown gate '{gate}'; expected one of {list(GATES)}"]
    ctx = Ctx(change_dir)
    out: list[str] = []
    for answer in gate_answers(ctx, gate):
        if answer.ok or answer.requirement.bit:
            continue
        if not human and answer.owner == "human":
            continue
        if answer.owner == "core" and answer.outcome is not None and answer.outcome.act is not None:
            continue  # 3.4 П3: the Core does it itself (the whole suite) in the `done` that records the gate
        outcome = answer.outcome
        assert outcome is not None
        unit = f" ({outcome.unit})" if outcome.unit else ""
        if outcome.state == "human" and not outcome.errors:
            # Worker-facing (A-11, B-7): the human decides; the Worker is pointed to `next`, never to
            # the `decide` command it could run itself when no password is set.
            out.append(f"Gate {gate}: {answer.id}{unit}: {outcome.instruction}; it waits for the human "
                       "(Human Gate) - run `deltafuse next`")
        elif outcome.errors:
            out.extend(outcome.errors)
        else:
            out.append(f"Gate {gate}: {answer.id}{unit}: {outcome.instruction}")
    return out


def render_table_markdown() -> str:
    """The gate table as docs/state-machine.md shows it, generated from TABLE (one definition)."""
    def rows(reqs: Iterable[Requirement]) -> list[str]:
        out = ["| id | owner | unit | fact |", "|---|---|---|---|"]
        for req in reqs:
            bit = " (bit)" if req.bit else ""
            out.append(f"| `{req.id}` | {req.owner} | {req.unit or '-'} | {req.fact}{bit} |")
        return out

    lines = ["**Prefix `open.*`** (every gate)", "", *rows(PREFIX)]
    for gate in GATES:
        lines += ["", f"**`{gate}`** (step {GATE_STEP[gate]})", "", *rows(TABLE[gate])]
    return "\n".join(lines) + "\n"
