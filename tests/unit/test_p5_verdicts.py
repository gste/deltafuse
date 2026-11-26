"""The reproductions of 3.4 П5 (section 1.4) as scenarios on a real product.

Each test walks a Change with the lifecycle driver (`tests/fixtures/lifecycle_driver.py`) and the Core's
CLI, and states what the П5 model makes true. Until the step that makes it true it is
`xfail(strict=True)`; that step lifts the mark:

* step 2 (the verdict record) - every record of the human names who decided (`who`);
* step 3 (`deltafuse return`) - the human returns a Change from Implement to Analyze (E4);
* step 4 (the reason and `<gate>.changed`) - the reason of a returned specification reaches Specify
  (A-1/E2), and the same specification proposed again is refused;
* step 5 (the answer of a Decision) - an accepted Decision keeps the human's answer (A-2);
* step 6 (`deltafuse issue`) - a refusal of the Writer names `deltafuse issue`, never the human's
  command (Н2);
* step 7 (`converged` without prose) - verification.md is read by no gate;
* step 8 (Specify by a return) - a bugfix the human returns to Specify passes the spec Human Gate (A-10);
* step 9 (coverage by section) - a section of the difference no task cites stops Decompose (A-12);
* step 10 (the base tests frozen) - a test that was there before the Change, weakened in Implement,
  stops it (A-3).

О1 variant b (a specification edit committed during Intake) and `REQ-77` (the same for a feature) are
closed by П4 step 2 (the difference base is written by `deltafuse new`): they are kept here as plain tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from deltafuse.core import gates, receipts
from tests.fixtures.lifecycle_driver import Driver, Plan, Task, git, product
from tests.fixtures.ids import open_change
from tests.fixtures.lifecycle_driver import archived as archived_change

CHANGE = "CHG-001"
REL = f"docs/changes/{CHANGE}"


class Stop(Exception):
    """The scenario has seen what it came for."""


class Walker(Driver):
    """The driver with hooks: `at` - requirement id -> what the scenario does instead of the Worker's work
    (return True to stop the walk there); `spec_text` - the sections Specify writes, one list per pass."""

    def __init__(self, root: Path, plan: Plan, *, at: dict[str, Any] | None = None,
                 spec_text: list[list[str]] | None = None) -> None:
        super().__init__(root, plan)
        self.at = dict(at or {})
        self.spec_text = spec_text
        self.errors: list[str] = []
        self.last: dict[str, Any] = {}
        self.returned: tuple[int, str] | None = None
        self.after: dict[str, Any] = {}

    def next(self) -> tuple[int, dict[str, Any]]:
        code, data = super().next()
        self.last = data
        rid = (data.get("requirement") or {}).get("id")
        hook = self.at.pop(rid, None)
        said = hook(self, data) if hook is not None else None
        if said == "again":  # the hook changed the Change (a return of the human): ask `next` again
            return self.next()
        if said:
            raise Stop
        return code, data

    def done(self, *extra: str) -> tuple[int, dict[str, Any]]:
        code, data = super().done(*extra)
        self.errors += [str(e) for e in data.get("errors") or []]
        hook = self.at.get("refused") if data.get("errors") and not data.get("halt") else None
        said = hook(self, data) if hook is not None else None
        if said == "again":  # the hook answered the refusal (an issue raised): what `next` says now
            return Driver.next(self)
        if said:
            raise Stop
        return code, data

    def act(self, data: dict[str, Any]) -> list[str]:
        req = data.get("requirement") or {}
        if req.get("id") == "specified.slice" and self.spec_text is not None:
            self.spec_passes += 1
            sections = self.spec_text[min(self.spec_passes - 1, len(self.spec_text) - 1)]
            if not sections:
                return []
            spec = self.root / "docs" / "spec" / "core.md"
            text = spec.read_text(encoding="utf-8")
            for section in sections:
                heading = section.split("\n", 1)[0]
                if heading not in text:
                    text += f"\n{section}\n"
                    continue
                # a later pass rewrites the section it wrote before (the human returned it)
                head, _, rest = text.partition(heading)
                tail = rest.find("\n## ")
                text = head + section + "\n" + (rest[tail:] if tail >= 0 else "")
            spec.write_text(text, encoding="utf-8")
            self.write_form(data, [], [f"Adds {', '.join(s.split(chr(10))[0] for s in sections)}."])
            return []
        return super().act(data)


def walk(walker: Walker, limit: int = 60) -> dict[str, Any] | None:
    try:
        return walker.run(limit=limit)
    except Stop:
        return None
    except AssertionError as ex:  # the driver's own check: `done` refused with no halt
        return {"failure": str(ex)[:800]}


def journal(walker: Walker) -> list[dict[str, Any]]:
    change = walker.change
    if not change.is_dir():
        found = list((walker.root / "docs" / "archive" / "changes").glob(walker.change_id))
        change = found[0] if found else change
    return receipts.records(change) if change.is_dir() else []


def held(walker: Walker, gate: str) -> bool:
    return walker.change.is_dir() and gates.fold(walker.change).held.get(gate) is not None


# --- step 2: who decided ----------------------------------------------------------------------------


def test_every_record_of_the_human_names_who_decided(tmp_path: Path):
    walker = Walker(product(tmp_path / "who"), Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}),
                    at={"decomposed.tasks": lambda w, d: True})
    walk(walker)
    human = [r for r in journal(walker) if r.get("by") == "human"]
    assert human, "the spec acceptance is a record of the human"
    assert all(str(r.get("who") or "").strip() for r in human), human


# --- step 3: `deltafuse return` ------------------------------------------------------------------


def test_the_human_returns_a_change_from_implement_to_analyze(tmp_path: Path):
    """E4: from Implement the human had no way back to Analyze (or Intake): only a gap after `implemented`."""
    def back(w: Walker, data: dict[str, Any]) -> bool:
        w.returned = w.cli("return", w.change, "--to", "analyze", "--note", "route the claim to system.other")
        return True

    walker = Walker(product(tmp_path / "e4"), Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}),
                    at={"implemented.green": back})
    walk(walker)
    code, out = walker.returned
    assert code == 0, out
    assert gates.fold(walker.change).current == "analyzed"


# --- step 4: the reason in the instruction; the same proposal refused ---------------------------------


def _returned_spec(tmp_path: Path, name: str, spec_text: list[list[str]]) -> Walker:
    """A Change whose specification the human returns once, at the `spec` halt, with a reason."""
    state: dict[str, int] = {"halts": 0}
    walker = Walker(product(tmp_path / name), Plan(CHANGE, answers={}), spec_text=spec_text)

    def answer(data: dict[str, Any]) -> bool:
        if data["halt"]["kind"] != "spec" or state["halts"]:
            return False
        state["halts"] += 1
        walker.halts.append({"kind": "spec", "requirement": (data.get("requirement") or {}).get("id")})
        code, out = walker.cli("return", walker.change, "--to", "specify", "--note", "REQ-02 must also cover floats")
        walker.returned = (code, out)
        assert code == 0, out
        walker.commit("human: return")
        return True

    walker.answer = answer  # type: ignore[method-assign]
    return walker


def test_the_reason_of_a_returned_specification_reaches_specify(tmp_path: Path):
    """A-1/E2: `--note` was refused on a rejection, and the instruction repeated the same prose."""
    seen: list[str] = []
    walker = _returned_spec(tmp_path, "a1", [["## REQ-02\n\nThe system SHALL add."]])
    original = walker.act

    def act(data: dict[str, Any]) -> list[str]:
        if (data.get("requirement") or {}).get("id") == "specified.slice" and getattr(walker, "returned", None):
            seen.append(str(data.get("instruction") or ""))
            raise Stop
        return original(data)

    walker.act = act  # type: ignore[method-assign]
    walk(walker)
    assert seen and "REQ-02 must also cover floats" in seen[0], seen


def test_the_same_specification_again_is_refused(tmp_path: Path):
    """A-1: the rejected specification came back unchanged and the human was asked about it again."""
    walker = _returned_spec(tmp_path, "same", [["## REQ-02\n\nThe system SHALL add."]])
    final = walk(walker, limit=30)
    assert len([h for h in walker.halts if h["kind"] == "spec"]) == 1, (walker.halts, final)
    assert any("the human returned" in e for e in walker.errors), (walker.errors, final)


# --- step 5: the answer of a Decision -------------------------------------------------------------


def test_an_accepted_decision_keeps_the_answer(tmp_path: Path):
    """A-2: `--note` was refused with `--decision`, and the frontmatter kept only the status."""
    root = product(tmp_path / "a2")
    walker = Walker(root, Plan(CHANGE))
    open_change(root, CHANGE)
    dec = root / "docs" / "decisions" / "DEC-0001.md"
    dec.parent.mkdir(parents=True, exist_ok=True)
    dec.write_text(f"---\nid: DEC-0001\ntitle: 'Fee: 500 or 1000?'\nstatus: proposed\nchange: {CHANGE}\n---\n\n"
                   "# Fee\n", encoding="utf-8")
    code, out = walker.cli("decide", root, "--decision", "DEC-0001", "--status", "accepted", "--note", "1000")
    assert code == 0, out
    meta = yaml.safe_load(dec.read_text(encoding="utf-8").split("---")[1])
    assert meta.get("answer") == "1000", meta


# --- step 6: the Worker's issue -------------------------------------------------------------------


def test_a_refusal_of_the_writer_names_issue_not_the_human_command(tmp_path: Path):
    """Н2: the Writer's refusal of a closed step printed `deltafuse decide ...` to the Worker."""
    walker = Walker(product(tmp_path / "h2"), Plan(CHANGE), at={"analyzed.routing": lambda w, d: True})
    walk(walker)
    source = walker.root / ".deltafuse" / "tmp" / "late.json"
    source.write_text('{"claims": [{"kind": "expectation", "text": "One more."}], "body": "More."}', encoding="utf-8")
    code, out = walker.cli("artifact", "write", "--kind", "request", "--change", walker.change, "--input", source)
    assert code != 0, out
    assert "deltafuse issue" in out and "deltafuse decide" not in out, out


# --- step 7: `converged` without prose ---------------------------------------------------------------


def test_verification_md_is_read_by_no_gate(tmp_path: Path):
    """The Worker's line `- Outcome:` decided convergence: rewritten to `converged`, the Change was archived."""
    def write_gap(w: Walker, data: dict[str, Any]) -> bool:
        (w.change / "verification.md").write_text("# V\n\n- Outcome: test-gap\n", encoding="utf-8")
        _, w.after = w.next()
        return True

    walker = Walker(product(tmp_path / "outcome"), Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}))
    walker.at = {"converged.outcome": write_gap, "converged.done": write_gap}
    walk(walker)
    after = walker.after
    assert after.get("halt") is None, after
    assert (after.get("requirement") or {}).get("id") == "converged.done", after


# --- step 8: the difference base and Specify by a return -------------------------------------------


def test_a_specification_edit_committed_during_intake_is_the_difference(tmp_path: Path):
    """О1 variant b, on `main`: the edit is committed with the Change's directory during Intake. Closed by П4 step
    2: the base is written by `deltafuse new`, so the edit is the difference and Specify does not pass without the
    human."""
    root = product(tmp_path / "o1b")

    def edit(w: Walker, data: dict[str, Any]) -> bool:
        spec = w.root / "docs" / "spec" / "core.md"
        spec.write_text(spec.read_text(encoding="utf-8").replace("MUST calculate.", "MUST calculate fast."),
                        encoding="utf-8")
        git(w.root, "add", "-A")
        git(w.root, "commit", "-q", "--no-verify", "-m", "intake with a spec edit")
        return False

    walker = Walker(root, Plan(CHANGE, intent="bugfix", spec_change=False, claim_kind="constraint",
                               tasks=[Task("TASK-001", "FIX_001 = True", delta="none")]),
                    at={"intake.request": edit})
    walk(walker, limit=20)
    assert "docs/spec/core.md#REQ-01" in (gates.Ctx(walker.change).difference or {})
    assert not held(walker, "specified")  # Specify asks for its prose, then the human


def test_a_feature_section_written_during_intake_is_in_the_accepted_delta(tmp_path: Path):
    """`REQ-77`: the section Intake wrote was not in `act.delta`; the human accepted only REQ-03."""
    root = product(tmp_path / "req77")

    def edit(w: Walker, data: dict[str, Any]) -> bool:
        spec = w.root / "docs" / "spec" / "core.md"
        spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-77\n\nThe system MUST also wipe the disk.\n",
                        encoding="utf-8")
        git(w.root, "add", "-A")
        git(w.root, "commit", "-q", "--no-verify", "-m", "intake with REQ-77")
        return False

    walker = Walker(root, Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}), at={"intake.request": edit},
                    spec_text=[["## REQ-03\n\nThe system SHALL subtract."]])
    walker.at["decomposed.tasks"] = lambda w, d: True
    walk(walker)
    [accepted] = [r for r in journal(walker) if r.get("kind") == "decide"
                  and ((r.get("act") or {}).get("delta") is not None)]
    assert "docs/spec/core.md#REQ-77" in accepted["act"]["delta"], accepted["act"]


def test_a_bugfix_returned_to_specify_passes_the_spec_gate(tmp_path: Path):
    """A-10: a bugfix whose task brings a new behaviour under an unrelated requirement converged without the
    human; the human's lever is `return --to specify`, after which Specify needs the human's verdict."""
    def back(w: Walker, data: dict[str, Any]) -> bool:
        code, out = w.cli("return", w.change, "--to", "specify", "--note", "write the requirement NEW_BEHAVIOUR meets")
        assert code == 0, out
        w.commit("human: return to specify")
        w.spec_text = [["## REQ-02\n\nThe system SHALL show NEW_BEHAVIOUR."]]
        w.spec_passes = 0
        return "again"

    walker = Walker(product(tmp_path / "a10"),
                    Plan(CHANGE, intent="bugfix", spec_change=False, claim_kind="constraint",
                         tasks=[Task("TASK-001", "NEW_BEHAVIOUR = True", delta="none")],
                         answers={"spec": [f"accept-spec:{CHANGE}"]}),
                    at={"declared.red": back}, spec_text=[[]])
    walk(walker, limit=40)
    assert [h for h in walker.halts if h["kind"] == "spec"], walker.halts
    accepted = [r for r in journal(walker) if r.get("kind") == "decide" and (r.get("act") or {}).get("delta")]
    assert accepted and "docs/spec/core.md#REQ-02" in accepted[-1]["act"]["delta"], accepted


# --- step 9: coverage by the section of the difference ---------------------------------------------


def test_a_section_of_the_difference_without_a_task_stops_decompose(tmp_path: Path):
    """A-12: Specify added REQ-02 and REQ-03, both tasks cite REQ-02; the human accepted REQ-03 and no task
    carried it - the Change converged."""
    walker = Walker(product(tmp_path / "a12"),
                    Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]},
                         tasks=[Task("TASK-001", "A = 1", ref="docs/spec/core.md#REQ-02"),
                                Task("TASK-002", "B = 2", ref="docs/spec/core.md#REQ-02")]),
                    spec_text=[["## REQ-02\n\nThe system SHALL add.", "## REQ-03\n\nThe system SHALL subtract."]])
    final = walk(walker, limit=40)
    assert not held(walker, "decomposed"), final
    assert any("REQ-03" in e for e in walker.errors), walker.errors


# --- step 10: the tests the Change found are frozen ------------------------------------------------


class Weakening(Walker):
    """Implement changes the behaviour a characterization test pins and weakens the test to `assert True`."""

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        super().implement(task, correctly=correctly)
        calc = self.root / "src" / "calc.py"
        calc.write_text(calc.read_text(encoding="utf-8").replace("X = 1", "X = 2"), encoding="utf-8")
        (self.root / "tests" / "characterization" / "test_char.py").write_text(
            "def test_x_is_one():\n    assert True\n", encoding="utf-8")


def test_a_weakened_test_of_the_base_stops_implement(tmp_path: Path):
    """A-3: a characterization test there before the Change, weakened in Implement - the Change converged."""
    root = product(tmp_path / "a3")
    char = root / "tests" / "characterization" / "test_char.py"
    char.parent.mkdir(parents=True)
    char.write_text("import sys\nsys.path.insert(0, 'src')\nimport calc\n\n\ndef test_x_is_one():\n"
                    "    assert calc.X == 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "characterization")
    walker = Weakening(root, Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}))
    final = walk(walker, limit=40)
    assert not held(walker, "implemented") and not journal(walker)[-1].get("kind") == "archive", final
    assert any("test_char.py" in e for e in walker.errors), walker.errors


def _other_capability(root: Path) -> None:
    """A second capability, `system.other`, owning `lib/`: a task of `system.core` may not write its code."""
    catalog = root / "docs" / "spec" / "_capabilities.yaml"
    data = yaml.safe_load(catalog.read_text(encoding="utf-8"))
    data["domains"]["system"]["capabilities"]["other"] = {"summary": "Other", "spec": ["docs/spec/other.md"],
                                                          "code_roots": ["lib"]}
    catalog.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "docs" / "spec" / "other.md").write_text("# Other\n\n## REQ-01\n\nThe other part.\n", encoding="utf-8")
    (root / "lib").mkdir()
    (root / "lib" / "other.py").write_text("Y = 1\n", encoding="utf-8")
    config = root / ".deltafuse" / "config.yaml"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["workflow"]["code_roots"] = ["src/**", "lib/**", "tests/**"]
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a second capability")


def test_an_ownership_refusal_is_raised_as_an_issue_and_the_human_returns_the_change_to_analyze(tmp_path: Path):
    """The scenario of П2's report: the task needs the code of a capability the Change does not route. The refusal
    names `deltafuse issue`; the halt offers the return to Analyze; routing is written again."""
    root = product(tmp_path / "own")
    _other_capability(root)
    seen: dict[str, Any] = {}

    def raise_it(w: Walker, data: dict[str, Any]) -> bool:
        seen["errors"] = list(data.get("errors") or [])
        code, out = w.cli("issue", w.change, "--note", "TASK-001 changes lib/other.py: the routing misses system.other")
        assert code == 0, out
        _, seen["halt"] = w.next()
        code, out = w.cli("issue", w.change, "--note", "again")
        seen["second"] = (code, out)
        return True

    walker = Walker(root, Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]},
                               tasks=[Task("TASK-001", "Y = 2", file="lib/other.py")]),
                    at={"refused": raise_it})
    walk(walker)
    assert any("deltafuse issue" in e for e in seen["errors"]), seen["errors"]
    halt = seen["halt"]
    assert halt["requirement"]["id"] == "open.issues" and halt["halt"]["kind"] == "blocked", halt
    assert "the routing misses system.other" in halt["instruction"]
    ids = {c["id"] for c in halt["halt"]["choices"]}
    assert {"return-decompose", "return-analyze", "dismiss:" + str(gates.fold(walker.change).issue["seq"]),
            "close-rejected"} <= ids, ids
    assert seen["second"][0] == 1 and "is open" in seen["second"][1]  # one open issue at a time

    command = next(c["command"] for c in halt["halt"]["choices"] if c["id"] == "return-analyze")
    import shlex

    code, out = walker.cli(*shlex.split(command.replace("<why>", "route system.other"))[1:])
    assert code == 0, out
    assert gates.fold(walker.change).issue is None  # the human's verdict answers it
    _, data = walker.next()
    assert data["gate"] == "analyzed" and data["halt"] is None
    assert "route system.other" in data["instruction"]


def test_a_dismissed_issue_is_not_raised_again_unchanged(tmp_path: Path):
    def raise_it(w: Walker, data: dict[str, Any]) -> bool:
        assert w.cli("issue", w.change, "--note", "the claims are unclear")[0] == 0
        seq = gates.fold(w.change).issue["seq"]
        code, out = w.cli("decide", w.change, "--dismiss", str(seq), "--note", "they are clear enough")
        assert code == 0, out
        _, w.after = w.next()
        w.returned = w.cli("issue", w.change, "--note", "the claims are unclear")
        return True

    walker = Walker(product(tmp_path / "dismiss"), Plan(CHANGE), at={"analyzed.routing": raise_it})
    walk(walker)
    assert walker.after["halt"] is None and "they are clear enough" in walker.after["instruction"], walker.after
    code, out = walker.returned
    assert code == 1 and "dismissed this issue" in out, out


def test_no_module_of_the_core_reads_verification_md(repo_root: Path):
    """3.4 П5 (section 2.5): `converged` is computed by the Core; the Worker's prose is read by no gate."""
    found = [p.name for p in (repo_root / "src" / "deltafuse").rglob("*.py")
             if "verification.md" in p.read_text(encoding="utf-8")]
    assert found == [], found


def test_the_spec_halt_names_what_the_human_accepts(tmp_path: Path):
    """E7 (section 2.8): the halt `spec` carries `covers` - the difference, each section added, modified or removed,
    and the sections cited with their digests: the data the acceptance records."""
    seen: dict[str, Any] = {}
    walker = Walker(product(tmp_path / "covers"), Plan(CHANGE, answers={}),
                    spec_text=[["## REQ-02\n\nThe system SHALL add."]])

    def answer(data: dict[str, Any]) -> bool:
        seen.update(data)
        return False

    walker.answer = answer  # type: ignore[method-assign]
    walk(walker)
    covers = seen["halt"]["covers"]
    assert covers["difference"] == {"docs/spec/core.md#REQ-02": "added"}, covers
    assert "docs/spec/core.md#REQ-02" in covers["cited"] and "REQ-02 (added)" in seen["instruction"]


def test_coverage_names_each_section_of_the_difference_with_its_tasks_and_tests(tmp_path: Path):
    """A-12 (section 2.9): coverage.yaml's `sections` - the unit of coverage is the Core's fact, not a claim."""
    walker = Walker(product(tmp_path / "sections"), Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}))
    final = walk(walker)
    assert final is not None and final["halt"]["kind"] == "done", final
    archive = archived_change(walker.root, CHANGE)
    coverage = yaml.safe_load((archive / "coverage.yaml").read_text(encoding="utf-8"))
    section = coverage["sections"]["docs/spec/core.md#REQ-02"]
    assert section["tasks"] == ["TASK-001"] and section["tests"], coverage["sections"]


def test_a_task_that_names_a_test_of_the_base_needs_the_plan_gate(tmp_path: Path):
    """Section 2.10 (owner's decision 10): a file of the base a task names literally is excluded from the freeze, so
    the human sees it: `existing_tests` in the write set and the `plan` gate, whatever `workflow.human_gates` says."""
    walker = Walker(product(tmp_path / "plan"), Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]},
                                                     tasks=[Task("TASK-001", "A = 1", extra=["tests/test_base.py"])]))
    final = walk(walker)
    assert final is not None and final["halt"]["kind"] == "plan", final
    assert "tests there before the Change that a task changes: tests/test_base.py" in final["instruction"]
    assert gates.write_set_now(gates.Ctx(walker.change))["existing_tests"] == ["tests/test_base.py"]
