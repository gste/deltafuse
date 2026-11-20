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
# The halt kinds of contract v1 a human requirement stops with.
HALT_KINDS = ("decision", "spec", "blocked", "done")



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
    blocked: dict[str, dict[str, Any]] = field(default_factory=dict)  # task -> its `done --blocked`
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

    def spec_verdict(self) -> dict[str, Any] | None:
        """The human's standing word on the specification: the latest `--spec` verdict no later
        verdict voided."""
        for row in reversed(self.verdicts):
            if (row.get("act") or {}).get("verdict") == "spec":
                return row
        return None

    def task_verdict(self, task: str) -> dict[str, Any] | None:
        for row in reversed(self.verdicts):
            act = row.get("act") or {}
            if act.get("verdict") == "task" and act.get("id") == task:
                return row
        return None

    def last_void(self) -> dict[str, Any] | None:
        return self.voids[-1] if self.voids else None


# The gate a verdict stands on: a later verdict that voids from it or an earlier gate drops it.
_VERDICT_GATE = {"spec": "specified"}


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
            if act.get("blocked") and isinstance(unit, str):
                state.blocked[unit] = row
            elif isinstance(step, str):
                state.bits[(step, unit if isinstance(unit, str) else None)] = row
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
                    if gate_index(_VERDICT_GATE.get(str((r.get("act") or {}).get("verdict")), GATES[0])) < first
                    or (r.get("act") or {}).get("verdict") not in _VERDICT_GATE
                ]
                state.voids.append(row)
            state.verdicts.append(row)
            if act.get("verdict") == "task" and isinstance(act.get("id"), str):
                state.blocked.pop(act["id"], None)  # the human answered the blocked task
            if act.get("verdict") == "close":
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
    def intent(self) -> str | None:
        """Intent as the intake gate recorded it (FL-1); change.yaml's while Intake is open."""
        record = self.state.held.get("intake")
        if record is not None:
            recorded = (record.get("act") or {}).get("intent")
            return recorded if isinstance(recorded, str) else None
        raw = (self.change_data or {}).get("intent")
        return raw if isinstance(raw, str) else None

    @property
    def intake_spec(self) -> str | None:
        record = self.state.held.get("intake")
        return (record.get("tree") or {}).get("spec") if record is not None else None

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
    def specify_skipped(self) -> bool:
        return self.cached("skip", lambda: _specify_skipped(self))

    @property
    def current_revision(self) -> str:
        from deltafuse.core.manifest import base_revision

        return self.cached("rev", lambda: base_revision(self.root))

    def record(self, phase: str, task: str | None = None) -> dict[str, Any] | None:
        name = "run" if phase == "verification" else task
        return self.cached(f"ev:{phase}:{name}", lambda: _load_mapping(self.path / "evidence" / phase / f"{name}.yaml"))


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
    if task in ctx.state.blocked:
        return "blocked"
    if _implemented(ctx, task):
        return "implemented"
    if red is not None and not _red_errors(ctx, task):
        return "declared"
    return "pending"


def _implemented(ctx: Ctx, task: str) -> bool:
    if proof_by_templates(ctx):
        # 3.4 П3: no freshness of Green per task - the final suite run shows nothing broke (decision 5).
        record = ctx.record("green", task)
        return record is not None and record.get("schema_version") == 4 and record.get("result") == "passed"
    phases = ("green", "regression") if ctx.route == "code" else ("green",)
    for phase in phases:
        record = ctx.record(phase, task)
        if record is None or record.get("result") != "passed" or record.get("exit_code") != 0:
            return False
        if record.get("base_revision") != ctx.current_revision:
            return False
    return True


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
        if verdict is not None and (verdict.get("act") or {}).get("status") == "cancelled":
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


def _specify_skipped(ctx: Ctx) -> bool:
    """`specified.needed`: a bugfix whose spec-delta changes nothing, on a specification Intake left
    untouched, skips Specify (FL-1)."""
    from deltafuse.core.fsm import _spec_delta_changes_spec
    from deltafuse.core.spec_acceptance import spec_tree_changes

    if ctx.intent != "bugfix" or _spec_delta_changes_spec(ctx.delta):
        return False
    return spec_tree_changes(ctx.path, ctx.root, ctx.intake_spec) == []


# --- commands a requirement hands out --------------------------------------------------------------


def _done(ctx: Ctx) -> str:
    return f"deltafuse done {ctx.rel}"


def _write(ctx: Ctx, kind: str) -> str:
    return f"deltafuse artifact write --kind {kind} --change {ctx.rel} --input .deltafuse/tmp/<file>.json"


def _evidence(ctx: Ctx, phase: str, task: str | None = None) -> str:
    flag = f" --task {task}" if task else ""
    if ctx.cached("templates", lambda: _templates_declared(ctx)):
        return f"deltafuse evidence {ctx.rel} --phase {phase}{flag}"  # 3.4 П3: the Core builds the command
    return f"deltafuse evidence {ctx.rel} --phase {phase}{flag} -- <test command>"


def _templates_declared(ctx: Ctx) -> bool:
    from deltafuse.core.test_runs import configured

    return configured(ctx.root)


def proof_by_templates(ctx: Ctx) -> bool:
    """The product declares `workflow.tests`: the Core runs its tests (3.4 П3), and the suite rows of the
    table replace the per-task regression, the freshness of Green and the verification run."""
    return bool(ctx.cached("templates", lambda: _templates_declared(ctx)))


def _runner(ctx: Ctx) -> Any:
    from deltafuse.core.test_runs import load

    templates = ctx.cached("runner", lambda: load(ctx.root))
    return templates if templates is not None and templates.runs_tests else None


def _suite_outcome(ctx: Ctx, *, role: str, instruction: str) -> tuple[Any, Outcome | None]:
    """(the suite record of the current code, or the `missing` outcome whose act runs it)."""
    from deltafuse.core import test_runs

    templates = _runner(ctx)
    record = test_runs.suite_record(ctx.path, ctx.root, templates)
    if record is not None:
        return record, None
    path, root = ctx.path, ctx.root
    return None, Outcome(
        "missing", instruction, do=[_done(ctx)],
        run=test_runs.run_description(root, path, templates, baseline=role == "baseline"),
        act=lambda: test_runs.run_suite(path, root, templates, role=role, held=True),
    )


def _decide(ctx: Ctx, args: str) -> str:
    return f"deltafuse decide {ctx.rel} {args}"


# --- the common prefix ---------------------------------------------------------------------------


def _open_pin(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.lock import product_pin_errors

    found = [e for e in product_pin_errors(ctx.root) if not e.startswith(_LEGACY_PREFIX)]
    if not found:
        return None
    return human("blocked", "this Core is not the one the product pins: run the pinned Core, or have the "
                 "human upgrade the product (`deltafuse init <product-root> --force`)", errors=found)


_LEGACY_PREFIX = "this product keeps the 3.3 journals"


def _open_legacy(ctx: Ctx) -> Outcome | None:
    refusal = receipts.legacy_refusal(ctx.root)
    if refusal is None:
        return None
    return human("blocked", "the product keeps the 3.3 journals: the human upgrades it with "
                 "`deltafuse init <product-root> --force`", errors=[refusal])


def _open_chain(ctx: Ctx) -> Outcome | None:
    if not ctx.state.chain_errors:
        return None
    return human(
        "blocked",
        f"the journal of {ctx.change_id} is damaged: the human restores {ctx.rel}/{receipts.JOURNAL} from git",
        errors=[f"{ctx.change_id}: {e}" for e in ctx.state.chain_errors],
    )


def _open_change(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.artifact_write import CHANGE_ID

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

    raw = config_section(ctx.root, "workflow").get("tests")
    if raw is None:
        return None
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
    from deltafuse.core.fsm import _hand_written_causes, _validate_package

    if ctx.state.held.get("decomposed") is not None:
        from deltafuse.core.leash import task_envelope_errors

        # The tasks' paths were fixed when Decompose closed (the Writer refuses to widen them); a
        # task widened past that gate is a hand edit only the human can settle (SEC-04).
        widened = task_envelope_errors(ctx.path)
        if widened:
            return human("blocked", "; ".join(widened) + ": a task's paths were widened after Decompose closed",
                         errors=widened)
    found, _ = _validate_package(ctx.path, None, judge_runs=False)
    if not found:
        return None
    found = _hand_written_causes(ctx.path, found) + found
    return errors_of(found, "fix the Change's artifacts with the Artifact Writer",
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
                            _decide(ctx, f"--decision {row['id']} --status {status}")))
    return human("decision", f"Change '{ctx.change_id}' waits for the human's answer to a Decision: "
                 + "; ".join(unresolved), choices, errors=unresolved)


def _open_decisions_recorded(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.integrity import find_unrecorded_terminal_decisions_for_change

    found = find_unrecorded_terminal_decisions_for_change(ctx.change_id, ctx.root)
    if not found:
        return None
    return human("blocked", "; ".join(found), errors=found)


def _open_blocked(ctx: Ctx) -> Outcome | None:
    for task in ctx.tasks:
        row = ctx.state.blocked.get(task)
        if row is None:
            continue
        why = str((row.get("act") or {}).get("blocked") or (row.get("act") or {}).get("why") or "").strip()
        return human(
            "blocked",
            f"Task {task} is blocked: it waits for the human"
            + (f" (the Worker said: {why})" if why else "")
            + f". The human cancels it, or reopens it for Declare with a note",
            [
                (f"cancel:{task}", f"Cancel {task}", _decide(ctx, f"--task {task} --status cancelled")),
                (f"reopen:{task}", f"Reopen {task} for Declare",
                 _decide(ctx, f'--task {task} --status reopened --note "<why>"')),
            ],
            unit=task,
        )
    return None


# --- intake ------------------------------------------------------------------------------------


def _intake_request(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.integrity import extract_claims_from_request

    request = ctx.path / "request.md"
    text = request.read_text(encoding="utf-8", errors="replace") if request.is_file() else ""
    if extract_claims_from_request(text):
        return None
    return missing(
        f"Normalize the request in {ctx.rel}/request.md: every material statement a claim `CR-001`, "
        "`CR-002`, ...",
        do=[_done(ctx)],
    )


def _intake_spec_clean(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _bugfix_intake_spec_errors

    if ctx.intent != "bugfix":
        return None
    return errors_of(_bugfix_intake_spec_errors(ctx.root),
                     "revert the uncommitted specification changes, or open the Change with another intent")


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


def gap_reopen(ctx: Ctx) -> dict[str, Any] | None:
    """The `act` of the standing gap reopen the Change is back in Analyze for, or None."""
    last = ctx.state.last_void()
    if last is None or void_from_of(last) != "analyzed":
        return None
    return dict(last.get("act") or {})


def _analyzed_gap(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import _ROUTING_READ, _ROUTING_WRITE, _SLICE_READ, _SLICE_WRITE
    from deltafuse.core.decide import latest_gap_reopen

    act = gap_reopen(ctx)
    if act is None or ctx.state.bit("analyze") is not None:
        return None
    info = latest_gap_reopen(ctx.path) or {}
    gap = act.get("gap") or info.get("gap") or "a gap"
    note = str(act.get("note") or info.get("note") or "").strip()
    where = f"{ctx.rel}/{info['path']}/" if info.get("path") else f"{ctx.rel}/reopened/"
    if gap == "tasks-missing":
        fix = ("Route each claim the gap names so a task carries its evidence: to the slice whose task "
               "implements and tests it (the claim in routing.yaml, the slices' claims), or keep it in its "
               "slice and Decompose gives that slice a task")
    else:
        fix = ("Bound the slices so Specify can write what the gap names: add the specification file to a "
               "slice's spec_refs, or route the capability that owns it and write its slice")
    return missing(
        f"Verify recorded '{gap}' and the human reopened the Change for Analyze; the verification is "
        f"archived in {where}. {fix}. Every slice is specified again after this"
        + (f". The human's note: {note}" if note else ""),
        do=[_write(ctx, "routing"), _write(ctx, "slice"), _done(ctx)],
        read=[*_ROUTING_READ, *_SLICE_READ, "docs/spec/**", f"docs/changes/*/{info.get('path', 'reopened')}/**"],
        write=list(dict.fromkeys([*_ROUTING_WRITE, *_SLICE_WRITE])),
    )


def _analyzed_slices(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import (
        analyze_allowed_read,
        analyze_allowed_write,
        catalog_spec_refs,
        next_slice_id,
        uncovered_primary_capabilities,
    )

    uncovered = uncovered_primary_capabilities(ctx.path)
    if not uncovered:
        return None
    cap = uncovered[0]
    refs = catalog_spec_refs(ctx.root, cap)
    sid = next_slice_id(ctx.path)
    return missing(
        f"Write slices/{sid}.md for {cap}" + (f" (its specification: {', '.join(refs)})" if refs else ""),
        unit=cap,
        do=[_write(ctx, "slice"), _done(ctx)],
        read=analyze_allowed_read("slice", refs), write=analyze_allowed_write("slice"),
    )


def _analyzed_name_family(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import unrouted_name_family_errors

    return errors_of(unrouted_name_family_errors(ctx.path, ctx.root), do=[_write(ctx, "routing"), _done(ctx)])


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


def _specified_needed(ctx: Ctx) -> Outcome | None:
    return None  # the Core's: when Specify is not needed the gate is recorded `skipped`


def _specified_slice(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.analyze import load_slice_records
    from deltafuse.core.specify import _SLICE_READ, _SLICE_WRITE, _unique_files, slice_spec_refs

    if ctx.specify_skipped:
        return None
    for record in load_slice_records(ctx.path):
        if ctx.state.bit("specify", record.slice_id) is not None:
            continue
        refs = slice_spec_refs(record, ctx.root)
        files = _unique_files(refs)
        return missing(
            f"Specify {record.slice_id} ({record.primary_capability}): write its requirements into "
            f"{', '.join(files) or 'the specification files it cites'} and list them in spec-delta.md",
            unit=record.slice_id,
            do=[_write(ctx, "spec-delta"), _done(ctx)],
            read=[*_SLICE_READ, *files], write=[*_SLICE_WRITE, *files],
        )
    return None


def _specified_delta(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _validate_specified_live_spec
    from deltafuse.core.schemas import SchemaRegistry
    from deltafuse.core.specify import _CLOSE_READ, _CLOSE_WRITE

    if ctx.specify_skipped:
        return None
    found: list[str] = []
    if not ctx.delta.is_file():
        found.append("Gate specified: spec-delta.md is missing")
    found += _validate_specified_live_spec(ctx.path, ctx.root, ctx.delta, SchemaRegistry())
    return errors_of(found, "fix the specification delta", do=[_write(ctx, "spec-delta"), _done(ctx)],
                     read=list(_CLOSE_READ), write=list(_CLOSE_WRITE))


def accepted_verdict(ctx: Ctx) -> dict[str, Any] | None:
    """The standing `--spec accepted` verdict on spec-delta.md as it is on disk, or None."""
    row = ctx.state.spec_verdict()
    if row is None:
        return None
    act = row.get("act") or {}
    if act.get("status") != "accepted" or not receipts.intact(row):
        return None
    if not ctx.delta.is_file() or (row.get("paths") or {}).get(ctx.delta_rel) != receipts.file_digest(ctx.delta):
        return None
    return row


def _specified_verdict(ctx: Ctx) -> Outcome | None:
    if ctx.specify_skipped or accepted_verdict(ctx) is not None:
        return None
    rows = [
        (f"{verb}-spec:{ctx.change_id}", f"{verb.capitalize()} specification for {ctx.change_id}",
         _decide(ctx, f"--spec --status {status}"))
        for verb, status in (("accept", "accepted"), ("reject", "rejected"))
    ]
    return human("spec", f"The specification of {ctx.change_id} waits for the human's verdict (spec-delta.md "
                 "and the sections it cites)", rows)


def _specified_drafts(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _draft_capability_errors

    if ctx.specify_skipped:
        return None
    found = _draft_capability_errors("specified", ctx.path, ctx.root)
    if not found:
        return None
    return human("blocked", "; ".join(found), errors=found)


# --- the specification every later gate stands on ----------------------------------------------


def specification_errors(ctx: Ctx, gate: str) -> list[str]:
    """The specification the human accepted is still the one on disk; a bugfix that skipped
    Specify left `docs/spec/**` as Intake recorded it (df-gates #1, FL-1, R3)."""
    from deltafuse.core.fsm import _accepted_text_errors, _unaccepted_spec_tree_errors

    from deltafuse.core.fsm import _spec_delta_changes_spec

    if accepted_verdict(ctx) is not None:
        return _accepted_text_errors(gate, ctx.root, ctx.delta_rel, ctx.path)
    if ctx.intent == "bugfix" and not _spec_delta_changes_spec(ctx.delta):
        return _unaccepted_spec_tree_errors(
            gate, {"spec": ctx.intake_spec}, ctx.root, ctx.path, has_delta=ctx.delta.is_file()
        )
    return [
        f"Gate {gate}: the specification is not accepted by the human, or spec-delta.md was edited since "
        "`deltafuse decide <change-dir> --spec --status accepted`, or a later verdict replaced it; a Change "
        "goes on only with the specification the human accepted"
    ]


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


def _decomposed_envelope(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.leash import task_envelope_errors, unreachable_green_errors

    found = task_envelope_errors(ctx.path) + [f"Gate decomposed: {e}" for e in unreachable_green_errors(ctx.path)]
    return errors_of(found, "fix the tasks' paths", do=[_write(ctx, "task"), _done(ctx)])


def _decomposed_done(ctx: Ctx) -> Outcome | None:
    if ctx.state.bit("decompose") is not None:
        return None
    return missing("When every requirement of the accepted specification has a task, say so: Decompose closes",
                   do=[_done(ctx)])


def _decomposed_baseline(ctx: Ctx) -> Outcome | None:
    """3.4 П3 section 6: the whole suite on the tree Decompose leaves, before any test of the Change - the
    "before" of a `preserves` task, the Change's timeouts, and a suite red before the Change stops it."""
    from deltafuse.core.test_runs import suite_failures

    if not proof_by_templates(ctx) or ctx.route != "code" or _runner(ctx) is None:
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
            [(f"cancel:{tid}", f"Cancel {tid}", _decide(ctx, f"--task {tid} --status cancelled"))],
            unit=tid,
        )
    return None


def _declare_instruction(ctx: Ctx, tid: str) -> str:
    from deltafuse.core.decide import latest_reopen

    reopen = latest_reopen(ctx.path, tid) if ctx.state.task_verdict(tid) is not None else None
    if reopen is None or (ctx.state.task_verdict(tid).get("act") or {}).get("status") != "reopened":
        return (f"Declare {tid}: write the test that shows the missing behaviour and record Red against the "
                "unchanged product")
    note = str(reopen.get("note") or "").strip()
    restored = [str(p) for p in reopen.get("restored") or []]
    return (
        f"Task {tid} was blocked and the human reopened it: its declared oracle was wrong. Its earlier evidence "
        f"is archived in {ctx.rel}/{reopen['path']}/ (red.yaml names the tests Red froze)"
        + (f"; its product files are back as the declared gate found them ({', '.join(restored)})" if restored else "")
        + ". Declare it again: fix the oracle so the accepted specification can pass it, and record Red"
        + (f". The human's note: {note}" if note else "")
    )


def _declared_red(ctx: Ctx) -> Outcome | None:
    for tid in ctx.tasks:
        if ctx.task_state(tid) in ("cancelled", "superseded", "blocked"):
            continue
        do = [_evidence(ctx, "red", tid), _done(ctx)]
        if ctx.record("red", tid) is None:
            return missing(_declare_instruction(ctx, tid), unit=tid, do=do, task_path=ctx.task_rel(tid))
        found = _red_errors(ctx, tid)
        if found:
            return errors_of(found, _declare_instruction(ctx, tid), unit=tid, do=do, task_path=ctx.task_rel(tid))
    return None


def _declared_paths(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _validate_evidence_changed_paths_contract

    return errors_of(_validate_evidence_changed_paths_contract(ctx.path, "red", route=ctx.route),
                     "record Red again with only the paths Declare may write")


# --- implemented -------------------------------------------------------------------------------


def _run_errors(ctx: Ctx, record: dict[str, Any], phase: str, label: str) -> list[str]:
    from deltafuse.core.fsm import _ran_no_test, _runner_errors
    from deltafuse.core.test_reports import suite_errors

    if record.get("schema_version") == 4:
        return []  # 3.4 П3: the Core ran it from the templates; green_record_errors judges the run
    found: list[str] = [f"{label}: {e}" for e in _runner_errors(record, ctx.route, ctx.root)]
    if record.get("result") != "passed":
        found.append(f"{label}: {phase} evidence must have result 'passed' (got '{record.get('result')}')")
    if record.get("exit_code") != 0:
        found.append(f"{label}: {phase} evidence must have exit_code 0 (got {record.get('exit_code')})")
    if ctx.route == "code":
        found += _ran_no_test(record, f"{label}: {phase}")
        if phase in ("regression", "verification"):
            found += [f"{label}: {e}" for e in suite_errors(phase, record.get("command"), record.get("tests"), ctx.root)]
    return found


def _implement_tasks(ctx: Ctx) -> list[str]:
    return [tid for tid in ctx.tasks if ctx.task_state(tid) not in ("cancelled", "superseded", "blocked")]


def _implement_do(ctx: Ctx, tid: str) -> list[str]:
    phases = ("green", "regression") if ctx.route == "code" and not proof_by_templates(ctx) else ("green",)
    return [*(_evidence(ctx, phase, tid) for phase in phases), _done(ctx)]


def _implemented_green(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import green_record_errors

    nothing_left = _declared_live(ctx)  # E6: a task closed after Declare leaves nothing to implement
    if nothing_left is not None:
        return nothing_left

    for tid in _implement_tasks(ctx):
        record = ctx.record("green", tid)
        instruction = f"Implement {tid}: change the product until the tests Red froze pass, and record Green"
        if ctx.route == "code" and not proof_by_templates(ctx):
            instruction += " and the full regression"
        if record is None:
            return missing(instruction, unit=tid, do=_implement_do(ctx, tid), task_path=ctx.task_rel(tid))
        label = f"green evidence '{tid}.yaml'"
        found = _run_errors(ctx, record, "green", label)
        found += [f"Gate implemented: {e}" for e in green_record_errors(
            ctx.path / "evidence" / "red" / f"{tid}.yaml", ctx.path / "evidence" / "green" / f"{tid}.yaml",
            ctx.root, route=ctx.route, label=label)]
        if found:
            return errors_of(found, instruction, unit=tid, do=_implement_do(ctx, tid), task_path=ctx.task_rel(tid))
    return None


def _implemented_regression(ctx: Ctx) -> Outcome | None:
    if ctx.route != "code" or proof_by_templates(ctx):
        return None  # 3.4 П3: one suite run per manifest (`implemented.suite`), not one per task
    for tid in _implement_tasks(ctx):
        record = ctx.record("regression", tid)
        do = [_evidence(ctx, "regression", tid), _done(ctx)]
        instruction = f"Record the full regression of {tid}"
        if record is None:
            return missing(instruction, unit=tid, do=do, task_path=ctx.task_rel(tid))
        found = _run_errors(ctx, record, "regression", f"regression evidence '{tid}.yaml'")
        if found:
            return errors_of(found, instruction, unit=tid, do=do, task_path=ctx.task_rel(tid))
    return None


def _implemented_current(ctx: Ctx) -> Outcome | None:
    if proof_by_templates(ctx):
        return None  # 3.4 П3, owner's decision 5: no freshness of Green per task
    phases = ("green", "regression") if ctx.route == "code" else ("green",)
    for tid in _implement_tasks(ctx):
        stale = [
            phase for phase in phases
            if ctx.record(phase, tid) is not None and ctx.record(phase, tid).get("base_revision") != ctx.current_revision
        ]
        if stale:
            return missing(
                f"The {' and '.join(stale)} evidence of {tid} predates later changes to the product or the "
                "specification: record it again on the current tree",
                unit=tid, do=[*(_evidence(ctx, phase, tid) for phase in stale), _done(ctx)],
                task_path=ctx.task_rel(tid),
            )
    return None


def _implemented_paths(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _validate_evidence_changed_paths_contract

    found = _validate_evidence_changed_paths_contract(ctx.path, "green", route=ctx.route)
    found += _validate_evidence_changed_paths_contract(ctx.path, "regression", route=ctx.route)
    return errors_of(found, "keep Implement's writes inside the tasks' paths")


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
    from deltafuse.core.test_runs import suite_failures

    if not proof_by_templates(ctx) or ctx.route != "code" or _runner(ctx) is None:
        return None
    record, waiting = _suite_outcome(
        ctx, role="run",
        instruction=f"The Core runs the whole suite on the current tree for the gate '{gate}'; the next `done` runs "
        "it (one run per tree - minutes on a large build)")
    if waiting is not None:
        return waiting
    found = suite_failures(record)
    expected = [str(t) for t in record.get("expected") or []]
    if expected:
        found.append(f"the suite on this tree ran while {expected[:5]} still failed as Red tests of tasks without a "
                     f"Green; record those Greens, or run the suite again (`deltafuse evidence {ctx.rel} --phase "
                     "suite`)")
    found += frozen_test_errors(ctx, record)
    return errors_of(found, "The whole suite did not pass on the current tree: fix the tests it names (the product, or "
                     "a test this Change broke), then `done` runs it again on the new tree", do=[_done(ctx)])


def _implemented_suite(ctx: Ctx) -> Outcome | None:
    return _suite_requirement(ctx, "implemented")


def _converged_suite(ctx: Ctx) -> Outcome | None:
    return _suite_requirement(ctx, "converged")


# --- converged ---------------------------------------------------------------------------------


def _converged_run(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import verification_coverage_errors, verification_verdict

    if proof_by_templates(ctx):
        return None  # 3.4 П3: `converged.suite` - the suite record of the gate's manifest
    if verification_verdict(ctx.path) not in (None, "converged") and (ctx.path / "verification.md").is_file():
        return None  # Verify recorded a gap or not-reproduced: `converged.outcome` halts for the human
    record = ctx.record("verification")
    do = [_evidence(ctx, "verification").replace(" -- <test command>", " -- <full test command>"), _done(ctx)]
    if record is None:
        return missing("Verify: run the whole suite and record it", do=do)
    found: list[str] = []
    if record.get("exit_code") != 0:
        found.append(f"verification evidence must have exit_code 0 (got {record.get('exit_code')})")
    if ctx.route == "code":
        from deltafuse.core.fsm import _ran_no_test, _runner_errors
        from deltafuse.core.test_reports import suite_errors

        found += [f"evidence/verification/run.yaml: {e}" for e in _runner_errors(record, ctx.route, ctx.root)]
        found += _ran_no_test(record, "evidence/verification/run.yaml: verification")
        found += [f"evidence/verification/run.yaml: {e}"
                  for e in suite_errors("verification", record.get("command"), record.get("tests"), ctx.root)]
        found += verification_coverage_errors(ctx.path)
    phases = ("green", "regression") if ctx.route == "code" else ("green",)
    stale = ["evidence/verification/run.yaml"] if record.get("base_revision") != ctx.current_revision else []
    stale += [
        f"evidence/{phase}/{tid}.yaml" for tid in _implement_tasks(ctx) for phase in phases
        if ctx.record(phase, tid) is not None and ctx.record(phase, tid).get("base_revision") != ctx.current_revision
    ]
    found += [
        f"{rel}: stale evidence: it was recorded on another tree than the current one; a later change moved the "
        "tree - restore it, or record it again on the current tree" for rel in stale
    ]
    return errors_of(found, "record verification again", do=do)


def _converged_outcome(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.decide import GAP_ROUTES
    from deltafuse.core.fsm import _verification_outcome_errors, verification_gap, verification_verdict

    ver = ctx.path / "verification.md"
    if not ver.is_file():
        return missing("Write verification.md: each claim against its evidence, and one `- Outcome:` line",
                       do=[_done(ctx)])
    verdict = verification_verdict(ctx.path)
    if verdict == "not-reproduced":
        return human(
            "blocked",
            f"Change {ctx.change_id}: Verify recorded `not-reproduced` in verification.md. The human closes it",
            [("close-not-reproduced", "Close as not reproduced",
              _decide(ctx, '--close --status not-reproduced --note "<what was tried>"'))],
        )
    gap = verification_gap(ctx.path)
    if gap is not None:
        choices: list[tuple[str, str, str | None]] = []
        if gap in GAP_ROUTES:
            choices.append((f"reopen-{gap}", f"Reopen for Analyze ({gap})",
                            _decide(ctx, f'--gap {gap} --status reopened --note "<what the gap names>"')))
        choices.append(("close-rejected", "Close as rejected", _decide(ctx, '--close --status rejected --note "<why>"')))
        return human(
            "blocked",
            f"Change {ctx.change_id}: Verify recorded the gap '{gap}' in verification.md, so it does not converge "
            "and is not repaired silently"
            + ("" if gap in GAP_ROUTES else "; the Core has no route back for this gap yet, the human settles it"),
            choices,
        )
    return errors_of(_verification_outcome_errors(ver), "fix the verdict line of verification.md", do=[_done(ctx)])


def _converged_claims(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import coverage_claim_errors

    return errors_of(coverage_claim_errors(ctx.path, ctx.route))


def _converged_delta_disk(ctx: Ctx) -> Outcome | None:
    from deltafuse.core.fsm import _spec_delta_ops, _validate_spec_delta_matches_disk

    if not ctx.delta.is_file():
        return None
    ops, parse_errs = _spec_delta_ops(ctx.delta)
    found = [f"Gate converged: {e}" for e in parse_errs]
    found += _validate_spec_delta_matches_disk(ctx.root, ops, gate="converged")
    return errors_of(found)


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
    _r("open.blocked", None, "human", None, "no unanswered `done --blocked`", _open_blocked),
    _r("open.package", None, "worker", None, "the Change's artifacts by their schemas", _open_package),
    _r("open.decisions", None, "human", None, "no proposed Decision of this Change", _open_decisions),
    _r("open.decisions_recorded", None, "human", None, "every decided Decision has its `decide` record",
       _open_decisions_recorded),
)

TABLE: dict[str, tuple[Requirement, ...]] = {
    "intake": (
        _r("intake.request", "intake", "worker", None, "request.md holds claims", _intake_request),
        _r("intake.spec_clean", "intake", "worker", None, "a bugfix starts on a committed specification",
           _intake_spec_clean),
        _r("intake.done", "intake", "worker", None, "`done` of Intake", _intake_done, bit=True),
    ),
    "analyzed": (
        _r("analyzed.routing", "analyzed", "worker", None, "routing.yaml", _analyzed_routing),
        _r("analyzed.gap", "analyzed", "worker", None, "after a reopened gap, the gap pass's `done`", _analyzed_gap,
           bit=True),
        _r("analyzed.slices", "analyzed", "worker", "capability", "a slice per primary capability", _analyzed_slices),
        _r("analyzed.name_family", "analyzed", "worker", None, "no unrouted name family", _analyzed_name_family),
        _r("analyzed.draft_code", "analyzed", "worker", None, "no draft capability over code", _analyzed_draft_code),
        _r("analyzed.coverage", "analyzed", "core", None, "coverage derives", _analyzed_coverage),
    ),
    "specified": (
        _r("specified.needed", "specified", "core", None, "Specify is needed", _specified_needed),
        _r("specified.slice", "specified", "worker", "slice", "`done` of each slice's Specify", _specified_slice,
           bit=True),
        _r("specified.delta", "specified", "worker", None, "the spec delta passes the machine checks", _specified_delta),
        _r("specified.verdict", "specified", "human", None, "the human accepted this specification", _specified_verdict),
        _r("specified.drafts", "specified", "human", None, "the routed capabilities are active", _specified_drafts),
    ),
    "decomposed": (
        _r("decomposed.tasks", "decomposed", "worker", None, "a task for every slice", _decomposed_tasks),
        _r("decomposed.spec", "decomposed", "worker", None, "the accepted specification stands",
           _spec_requirement("decomposed")),
        _r("decomposed.envelope", "decomposed", "worker", None, "the tasks' paths", _decomposed_envelope),
        _r("decomposed.done", "decomposed", "worker", None, "`done` of Decompose", _decomposed_done, bit=True),
        _r("decomposed.baseline", "decomposed", "core", None, "the suite on the gate's tree, nothing unexpected",
           _decomposed_baseline),
    ),
    "declared": (
        _r("declared.live", "declared", "human", None, "a live task", _declared_live),
        _r("declared.contradiction", "declared", "human", "task", "no already-green Red against a delta",
           _declared_contradiction),
        _r("declared.red", "declared", "worker", "task", "an authentic Red per task", _declared_red),
        _r("declared.paths", "declared", "worker", None, "Red's paths inside Declare", _declared_paths),
        _r("declared.spec", "declared", "worker", None, "the accepted specification stands",
           _spec_requirement("declared")),
    ),
    "implemented": (
        _r("implemented.green", "implemented", "worker", "task", "an authentic Green per task", _implemented_green),
        _r("implemented.regression", "implemented", "worker", "task", "a regression per task (route code)",
           _implemented_regression),
        _r("implemented.current", "implemented", "worker", "task", "Green and regression on the current tree",
           _implemented_current),
        _r("implemented.paths", "implemented", "worker", None, "Implement's paths", _implemented_paths),
        _r("implemented.spec", "implemented", "worker", None, "the accepted specification stands",
           _spec_requirement("implemented")),
        _r("implemented.suite", "implemented", "core", None,
           "the suite on the current tree passes; every frozen test passed", _implemented_suite),
        _r("implemented.coverage", "implemented", "core", None, "coverage.yaml with the evidence summary",
           _core_requirement),
    ),
    "converged": (
        _r("converged.run", "converged", "worker", None, "a full verification run", _converged_run),
        _r("converged.suite", "converged", "core", None, "the suite on the gate's tree passes", _converged_suite),
        _r("converged.outcome", "converged", "worker", None, "verification.md records `converged`",
           _converged_outcome),
        _r("converged.claims", "converged", "worker", None, "every claim has its tasks' evidence", _converged_claims),
        _r("converged.delta_disk", "converged", "worker", None, "the spec delta matches the disk", _converged_delta_disk),
        _r("converged.drafts", "converged", "human", None, "no draft capability", _converged_drafts),
        _r("converged.spec", "converged", "worker", None, "the accepted specification stands",
           _spec_requirement("converged")),
        _r("converged.trace", "converged", "core", None, "the trace warnings are written", _core_requirement),
    ),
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
    return Answer(req, req.check(ctx))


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
