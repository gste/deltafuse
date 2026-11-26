"""The reproductions of 3.4 П4 (section 1.3) as scenarios on a real product.

A Change that changes no behaviour - a refactoring, a dependency update - is walked with the lifecycle
driver (`tests/fixtures/lifecycle_driver.py`) or, for the suite records, with the evidence kit. Each test
states what the П4 model makes true; until the step that makes it true it is `xfail(strict=True)`, and
that step lifts the mark:

* step 3 (Specify without the label) - a Change whose specification stands is not stuck at
  `specified.delta`; with no claim that expects a new behaviour it passes Specify without the human; with
  one the `spec` halt names it; the label `intent` does not decide whether the human is asked;
* step 5 (`preserves` on the gates) - a refactoring converges as a `preserves` task; "the product
  changed" is judged against the `decomposed` gate's manifest; a suite run on the baseline's own tree
  keeps the baseline, and the gate's tree needs no second run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from deltafuse.core import gates, manifest, receipts, test_runs, writeset
from deltafuse.core.evidence import run_evidence
from tests.fixtures.evidence_kit import write
from tests.fixtures.lifecycle_driver import Driver, Plan, Task, product
from tests.unit.test_p3_red import python_product

CHANGE = "CHG-001"


class Stop(Exception):
    """The scenario has seen what it came for."""


class Refactoring(Driver):
    """The Worker of a Change that changes no requirement: Specify writes nothing and says `done`; a
    `preserves` task moves `add` into `src/ops.py` and keeps every test as it is."""

    def __init__(self, root: Path, plan: Plan, *, claim_kind: str = "expectation", stop_at: str | None = None,
                 prose: bool = False) -> None:
        super().__init__(root, plan)
        self.claim_kind = claim_kind
        self.stop_at = stop_at
        self.prose = prose  # Specify also writes its prose and Analyze anchors the slice (runs 2-4)

    def next(self) -> tuple[int, dict[str, Any]]:
        if self.stop_at and self.change.is_dir() and gates.fold(self.change).held.get(self.stop_at) is not None:
            raise Stop
        return super().next()

    def write(self, kind: str, envelope: dict[str, Any]) -> None:
        if kind == "slice" and self.prose:
            envelope.setdefault("fields", {})["spec_refs"] = ["docs/spec/core.md#REQ-01"]
        super().write(kind, envelope)

    def paths(self, task: Task) -> list[str]:
        if task.delta == "preserves":
            return ["src/calc.py", "src/ops.py"]  # the product only: a `preserves` task lists no test
        return super().paths(task)

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        if task.delta != "preserves":
            return super().implement(task, correctly=correctly)
        (self.root / "src" / "ops.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        calc = self.root / "src" / "calc.py"
        calc.write_text(calc.read_text(encoding="utf-8") + "from ops import add  # moved\n", encoding="utf-8")

    def act(self, data: dict[str, Any]) -> list[str]:
        req = data.get("requirement") or {}
        rid = req.get("id")
        if rid == "intake.request":
            self.write_form(data, [self.claim_kind], [f"{t.tid} keeps working." for t in self.plan.tasks]
                            + ["Move `add` into its own module.\n\n## Provenance\n\nTest."], items=len(self.plan.tasks))
            return []
        if rid == "specified.slice":
            self.spec_passes += 1
            if self.prose:
                self.write_form(data, [], ["No requirement changes: REQ-01 stands as it is."])
            return []  # the requirements stand: nothing to write, `done` says so
        if rid == "implemented.preserves":
            self.implement(self.task_of(req.get("unit")))
            return []
        return super().act(data)


def walk(tmp_path: Path, name: str, *, intent: str = "refactor", delta: str = "none", claim_kind: str = "expectation",
         stop_at: str | None = None, answers: dict[str, list[str]] | None = None,
         prose: bool = True) -> tuple[Refactoring, dict[str, Any] | None]:
    root = product(tmp_path / name)
    plan = Plan(CHANGE, intent=intent, spec_change=False, tasks=[Task("TASK-001", "X = 1", delta=delta)],
                answers=answers if answers is not None else {"spec": [f"accept-spec:{CHANGE}"]})
    driver = Refactoring(root, plan, claim_kind=claim_kind, stop_at=stop_at, prose=prose)
    try:
        final = driver.run(limit=40)
    except Stop:
        final = None
    except AssertionError as ex:  # the driver's own check: `done` refused with no halt
        final = {"failure": str(ex)[:600]}
    return driver, final


def held(driver: Driver, gate: str) -> bool:
    return driver.change.is_dir() and gates.fold(driver.change).held.get(gate) is not None


def journal(driver: Driver) -> list[dict[str, Any]]:
    return receipts.records(driver.change) if driver.change.is_dir() else []


# --- step 3: Specify without the label ------------------------------------------------------------


def test_a_change_that_specifies_nothing_is_not_stuck_at_specified_delta(tmp_path: Path):
    """Run 1: the slice cites its file (the default spec_refs), Specify writes nothing - `done` at
    `specified.delta` refused with an error its `do` cannot fix, and no halt."""
    driver, final = walk(tmp_path, "honest", stop_at="specified", prose=False)
    assert 1 not in driver.done_exits, final
    assert held(driver, "specified")


def test_an_empty_difference_without_an_expectation_passes_specify_without_the_human(tmp_path: Path):
    """Run 2 and 3: the human accepted `delta: {}` - nothing for them to read."""
    driver, final = walk(tmp_path, "constraint", claim_kind="constraint", stop_at="specified")
    assert [h for h in driver.halts if h["kind"] == "spec"] == []
    assert held(driver, "specified"), final
    assert not [r for r in journal(driver) if (r.get("act") or {}).get("subject") == "spec"]


def test_an_empty_difference_with_an_expectation_names_it_at_the_spec_halt(tmp_path: Path):
    root = product(tmp_path / "expectation")
    plan = Plan(CHANGE, intent="refactor", spec_change=False, tasks=[Task("TASK-001", "X = 1", delta="none")])
    driver = Refactoring(root, plan, stop_at="specified", prose=True)
    final = driver.run(limit=20)  # no answer: the run ends at the halt
    assert final["halt"]["kind"] == "spec", final
    assert "CR-001" in final["instruction"] and "expectation" in final["instruction"], final["instruction"]
    assert {c["id"] for c in final["halt"]["choices"]} >= {f"accept-spec:{driver.change_id}", "return-specify"}


def test_the_label_does_not_decide_whether_the_human_is_asked(tmp_path: Path):
    """Runs 3 and 4: the same Change as `refactor` stops for the human, as `bugfix` it does not."""
    refactor, _ = walk(tmp_path, "refactor", intent="refactor", stop_at="specified")
    bugfix, _ = walk(tmp_path, "bugfix", intent="bugfix", stop_at="specified")
    assert refactor.halts == bugfix.halts, (refactor.halts, bugfix.halts)
    assert held(refactor, "specified") and held(bugfix, "specified")


# --- step 4: the proof kind `preserves` -----------------------------------------------------------


def _specified(tmp_path: Path, repo_root: Path, *, new_requirement: bool = False):
    """A Change at Decompose; with *new_requirement* its difference adds REQ-02 (the human accepted it)."""
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-401", title="Refactor").step_intake().step_analyze()
    if new_requirement:
        spec = tmp_path / "docs" / "spec" / "core.md"
        spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nThe system SHALL subtract.\n",
                        encoding="utf-8")
    return builder.step_specify()


def _task(change: Path, **fields: Any):
    from deltafuse.core.writer import write_artifact

    row = {"slice": "system.core", "title": "Move add into ops", "depends_on": [], "requirement_delta": "preserves",
           "spec_refs": ["docs/spec/core.md#REQ-01"], "allowed_paths": ["src/core.py", "src/ops.py"], **fields}
    return write_artifact(change, "task", identity="TASK-001", fields=row, body="Move `add` into its own module.")


def _refused(change: Path, **fields: Any) -> str:
    from deltafuse.core.writer import Refused

    with pytest.raises(Refused) as caught:
        _task(change, **fields)
    return str(caught.value)


def test_a_preserves_task_lists_the_product_and_no_test(tmp_path: Path, repo_root: Path):
    """Owner's decision 5: a task that keeps every test as it is does not list one; it changes the product."""
    change = _specified(tmp_path, repo_root).change_dir
    assert "lists no test path (tests/test_ops.py)" in _refused(
        change, allowed_paths=["src/core.py", "tests/test_ops.py"])
    assert "name the product files it changes" in _refused(change, allowed_paths=["tests/**"])
    assert "name a requirement the task keeps" in _refused(change, spec_refs=["docs/spec/core.md"])
    _task(change)
    assert (change / "tasks" / "TASK-001.md").is_file()


def test_a_preserves_task_does_not_name_a_requirement_the_change_adds(tmp_path: Path, repo_root: Path):
    """Section 2.3: the task that delivers a changed requirement is `changes`; a `preserves` task may stand in
    the same Change on another section (owner's decision 6)."""
    change = _specified(tmp_path, repo_root, new_requirement=True).change_dir
    assert "REQ-02 is a requirement this Change adds or modifies" in _refused(
        change, spec_refs=["docs/spec/core.md#REQ-02"])
    _task(change)


def test_the_form_names_the_three_proof_kinds():
    from deltafuse.core.model import KINDS

    field = next(f for f in KINDS["task"].fields if f.name == "requirement_delta")
    assert field.type.values == ("none", "changes", "preserves")
    assert "preserves" in field.instruction and "the whole suite before and after" in field.instruction


# --- step 5: `preserves` on the gates ------------------------------------------------------------


def test_a_refactoring_converges_as_a_preserves_task(tmp_path: Path):
    """E3 (run 2): a refactoring guarded by a passing test is `superseded` and the Change cannot converge;
    run 3: it converges only with a forged Red. A `preserves` task writes no test."""
    driver, final = walk(tmp_path, "preserves", delta="preserves", claim_kind="constraint", answers={})
    assert final is not None and final["halt"]["kind"] == "done", final
    assert driver.halts == [], driver.halts  # no human on the way
    assert (driver.root / "src" / "ops.py").is_file()
    assert not list((driver.root / "tests").glob("test_task_*.py"))  # no forged Red


def _baseline(change: Path) -> None:
    waiting = gates._decomposed_baseline(gates.Ctx(change))
    assert waiting is not None and waiting.act is not None, waiting
    waiting.act()


def test_preserves_sees_no_product_change_when_nothing_was_edited(tmp_path: Path, repo_root: Path):
    """The П2+П3 seam (`repro_preserves.py`): the baseline is taken before the gate holds the write set, the
    gate's manifest holds `requirements.txt` (outside the code roots) - nothing edited, yet "changed"."""
    out = tmp_path / "p"
    write(out / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(out / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    write(out / "requirements.txt", "pyyaml==6.0.1\n")
    builder = python_product(out, repo_root)
    change = builder.change_dir
    task = change / "tasks" / "TASK-001.md"
    task.write_text(task.read_text(encoding="utf-8").replace("allowed_paths: [src/calc.py,",
                                                             "allowed_paths: [src/calc.py, requirements.txt,"),
                    encoding="utf-8")
    _baseline(change)
    ws = writeset.compute(change, held={})
    assert "requirements.txt" in (ws.get("paths") or [])
    tree = manifest.record_tree(out, change, write_set=ws)
    receipts.append(change, change="CHG-900", kind="gate", act={"gate": "decomposed", "write_set": ws}, tree=tree)
    found = test_runs.preserves_errors(change, "TASK-001")
    assert any("changed no product file" in e for e in found), found
    # The baseline ran on the tree the gate records: no second whole run on the unchanged tree.
    assert test_runs.suite_record(change, out, test_runs.load(out)) is not None


def test_a_suite_run_on_the_baseline_tree_keeps_the_baseline(tmp_path: Path, repo_root: Path):
    """`repro_baseline_overwrite.py`: `evidence --phase suite`, which a Worker may run to see it broke
    nothing, replaced the baseline record of the same tree with a `run` one."""
    out = tmp_path / "p"
    write(out / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(out / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    builder = python_product(out, repo_root)
    _baseline(builder.change_dir)
    assert (test_runs.baseline_record(builder.change_dir) or {}).get("role") == "baseline"
    assert run_evidence(builder.change_dir, phase="suite").authentic
    assert test_runs.baseline_record(builder.change_dir) is not None


def _preserves_kit(out: Path, repo_root: Path):
    """The evidence kit's Change with its one task turned `preserves` (the product only)."""
    write(out / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(out / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    builder = python_product(out, repo_root)
    task = builder.change_dir / "tasks" / "TASK-001.md"
    text = task.read_text(encoding="utf-8").replace("requirement_delta: changes", "requirement_delta: preserves")
    task.write_text(text, encoding="utf-8")
    builder.vouch_written()
    return builder


def test_a_preserves_task_has_no_red_and_is_implemented_by_the_product_change(tmp_path: Path, repo_root: Path):
    from deltafuse.core.evidence import EvidenceRunError

    change = _preserves_kit(tmp_path / "p", repo_root).change_dir
    with pytest.raises(EvidenceRunError, match="keeps the behaviour"):
        run_evidence(change, phase="red", task="TASK-001")
    ctx = gates.Ctx(change)
    assert ctx.task_state("TASK-001") == "pending"
    assert gates._declared_red(ctx) is None  # no Red is asked of it
    waiting = gates._implemented_preserves(ctx)
    assert waiting.state == "missing" and waiting.unit == "TASK-001" and waiting.run["template"] == "suite"
    assert "keep every test as it is" in waiting.instruction
    write(tmp_path / "p" / "src" / "calc.py", "def add(a, b):\n    return sum((a, b))\n")
    ctx = gates.Ctx(change)
    assert gates._implemented_preserves(ctx) is None and ctx.task_state("TASK-001") == "implemented"
    assert gates._implemented_green(ctx) is None  # no Green either
    write(tmp_path / "p" / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) > 0\n")
    assert gates._implemented_preserves(gates.Ctx(change)) is None  # 3.4 П5: the tests are every task's
    found = gates._implemented_suite(gates.Ctx(change))
    assert found.state == "errors" and any("tests/test_calc.py" in e for e in found.errors), found.errors


def test_verify_reads_the_suite_record_of_a_preserves_task(tmp_path: Path, repo_root: Path):
    from deltafuse.core.fsm import task_evidence_summary

    out = tmp_path / "p"
    change = _preserves_kit(out, repo_root).change_dir
    write(out / "src" / "calc.py", "def add(a, b):\n    return sum((a, b))\n")
    assert run_evidence(change, phase="suite").authentic
    row = task_evidence_summary(change, out)["TASK-001"]
    assert row["red"] == row["green"] == "not owed (preserves)" and row["problems"] == []
    assert "passed on the current tree" in row["suite"] and "record evidence/suite/" in row["suite"]
