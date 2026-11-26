"""E2E of 3.4 П5: the human's verdict is one record; returns, issues, the answer of a Decision, frozen tests.

The lifecycle driver walks each Change from Intake to the archive, the human answering every halt by the
choice id the halt offers (`return-specify`, `return-declare:<task>`, `accept-plan:<CHG>`, ...). The
journal of every archived Change holds the new record only: `subject`, `decision`, `note`, `was`, `who` -
no `verdict` or `status`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.receipts import records
from tests.fixtures.lifecycle_driver import Plan, Task, git, product
from tests.unit.test_p5_verdicts import Walker, walk

CHANGE = "CHG-990"


def _archived(walker: Walker) -> Path:
    [archive] = (walker.root / "docs" / "archive" / "changes").glob(f"*-{walker.plan.change}")
    return archive


def _human(archive: Path) -> list[dict[str, Any]]:
    rows = [r for r in records(archive) if r["kind"] == "decide"]
    for row in rows:
        act = row["act"]
        assert "verdict" not in act and "status" not in act, act  # the hard switch of section 6
        assert act["subject"] and act["decision"] and row["who"], row
    return rows


def _converged(walker: Walker, final: dict[str, Any] | None) -> Path:
    assert final is not None and final["halt"]["kind"] == "done", final
    archive = _archived(walker)
    assert [r["act"]["gate"] for r in records(archive) if r["kind"] == "gate"][-1] == "converged"
    return archive


def test_a_returned_specification_with_a_reason_is_specified_otherwise_and_accepted(tmp_path: Path):
    seen: list[str] = []
    walker = Walker(product(tmp_path / "spec"),
                    Plan(CHANGE, answers={"spec": ["return-specify", f"accept-spec:{CHANGE}"]}),
                    spec_text=[["## REQ-02\n\nThe system SHALL add."],
                               ["## REQ-02\n\nThe system SHALL add, floats too."]])
    original = walker.act

    def act(data: dict[str, Any]) -> list[str]:
        if (data.get("requirement") or {}).get("id") == "specified.slice":
            seen.append(str(data.get("instruction") or ""))
        return original(data)

    walker.act = act  # type: ignore[method-assign]
    archive = _converged(walker, walk(walker))
    assert len(seen) == 2 and "returned the Change to Specify" in seen[1], seen
    decisions = [(r["act"]["subject"], r["act"]["decision"]) for r in _human(archive)]
    assert decisions == [("spec", "returned"), ("spec", "accepted")], decisions
    assert "floats too" in (walker.root / "docs" / "spec" / "core.md").read_text(encoding="utf-8")


def test_an_issue_in_implement_is_returned_to_declare_and_the_change_converges(tmp_path: Path):
    walker = Walker(product(tmp_path / "issue"),
                    Plan(CHANGE, blocked_once={"TASK-001"},
                         answers={"spec": [f"accept-spec:{CHANGE}"], "open.issues": ["return-declare:TASK-001"]}))
    archive = _converged(walker, walk(walker))
    assert any(h["requirement"] == "open.issues" for h in walker.halts)
    kinds = [r["kind"] for r in records(archive)]
    assert "issue" in kinds
    returned = [r for r in _human(archive) if r["act"]["decision"] == "returned"]
    assert returned and returned[0]["act"]["to"] == "declare" and returned[0]["act"]["task"] == "TASK-001"


def test_a_bugfix_returned_to_specify_gets_its_requirement_and_converges(tmp_path: Path):
    """A-10: the human's lever - a bugfix whose behaviour no requirement describes goes through the spec gate."""
    def back(w: Walker, data: dict[str, Any]) -> Any:
        code, out = w.cli("return", w.change, "--to", "specify", "--note", "write the requirement NEW_BEHAVIOUR meets")
        assert code == 0, out
        w.commit("human: return to specify")
        w.spec_text = [["## REQ-02\n\nThe system SHALL show NEW_BEHAVIOUR."]]
        w.plan.spec_change = True
        w.plan.tasks[0].delta = "changes"  # the task now delivers the requirement Specify writes
        return "again"

    walker = Walker(product(tmp_path / "bugfix"),
                    Plan(CHANGE, intent="bugfix", spec_change=False, claim_kind="constraint",
                         tasks=[Task("TASK-001", "NEW_BEHAVIOUR = True", delta="none")],
                         answers={"spec": [f"accept-spec:{CHANGE}"]}),
                    at={"declared.red": back}, spec_text=[[]])
    archive = _converged(walker, walk(walker))
    accepted = [r for r in _human(archive) if r["act"]["decision"] == "accepted"]
    assert accepted and "docs/spec/core.md#REQ-02" in accepted[-1]["act"]["delta"]
    coverage = yaml.safe_load((archive / "coverage.yaml").read_text(encoding="utf-8"))
    assert coverage["sections"]["docs/spec/core.md#REQ-02"]["tasks"] == ["TASK-001"]


def test_a_decision_answered_with_its_answer_reaches_the_worker(tmp_path: Path):
    """A-2: the answer is in the Decision's frontmatter and in the instruction of the step it was given in."""
    seen: list[str] = []

    def propose(w: Walker, data: dict[str, Any]) -> Any:
        dec = w.root / "docs" / "decisions" / "DEC-0001.md"
        dec.parent.mkdir(parents=True, exist_ok=True)
        dec.write_text(f"---\nid: DEC-0001\ntitle: 'Fee: 500 or 1000?'\nstatus: proposed\nchange: {CHANGE}\n---\n\n"
                       "# Fee\n", encoding="utf-8")
        git(w.root, "add", "-A")
        git(w.root, "commit", "-q", "--no-verify", "-m", "a Decision")
        return "again"

    def look(w: Walker, data: dict[str, Any]) -> Any:
        seen.append(str(data.get("instruction") or ""))
        return None

    walker = Walker(product(tmp_path / "decision"),
                    Plan(CHANGE, answers={"decision": ["accept:DEC-0001"], "spec": [f"accept-spec:{CHANGE}"]}),
                    at={"analyzed.routing": propose, "analyzed.slices": look})
    _converged(walker, walk(walker))
    meta = yaml.safe_load((walker.root / "docs" / "decisions" / "DEC-0001.md").read_text(encoding="utf-8").split("---")[1])
    assert (meta["status"], meta["answer"]) == ("accepted", "the answer")
    assert seen and "answered DEC-0001 (accepted): the answer" in seen[0], seen


class EditsTheBase(Walker):
    """Implement changes what `tests/test_base.py` checks; after the human returns the plan the task names the file."""

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        super().implement(task, correctly=correctly)
        (self.root / "tests" / "test_base.py").write_text("def test_base():\n    assert 1 + 1 == 2\n", encoding="utf-8")


def test_a_changed_test_of_the_base_is_refused_until_the_human_sees_it_in_the_plan(tmp_path: Path):
    """A-3: the tests the Change found are frozen; a task changes one only by naming its file, which puts the plan
    in front of the human (`existing_tests`)."""
    def refused(w: Walker, data: dict[str, Any]) -> Any:
        if (data.get("requirement") or {}).get("id") != "implemented.suite":
            return None
        w.refusal = data
        code, out = w.cli("issue", w.change, "--note", "TASK-001 changes what tests/test_base.py checks")
        assert code == 0, out
        w.plan.tasks[0].extra = ["tests/test_base.py"]
        w.plan.answers["open.issues"] = ["return-decompose"]
        return "again"

    walker = EditsTheBase(product(tmp_path / "base"),
                          Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"], "plan": [f"accept-plan:{CHANGE}"]}),
                          at={"refused": refused})
    archive = _converged(walker, walk(walker, limit=80))
    assert "tests/test_base.py" in " ".join(walker.refusal["errors"])
    assert [h["kind"] for h in walker.halts].count("plan") == 1, walker.halts
    decomposed = [r for r in records(archive) if r["kind"] == "gate" and r["act"]["gate"] == "decomposed"]
    assert decomposed[-1]["act"]["write_set"]["existing_tests"] == ["tests/test_base.py"]
