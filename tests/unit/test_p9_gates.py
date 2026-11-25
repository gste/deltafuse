"""3.4 П9: one gate table, and a Change's state folded from its records.

The first requirement that does not hold answers both questions - what is next (and whose), and
whether the gate may be recorded. These tests pin the table's shape and the situations the queue
and the gate used to answer separately (project document, section 1.3).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core import gates
from deltafuse.core.installer import install
from deltafuse.core.lifecycle import LIFECYCLE
from tests.fixtures.change_builder import MockChangeBuilder, record


def _product(tmp_path: Path, repo_root: Path) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    return tmp_path


def _first(change_dir: Path) -> gates.Answer | None:
    return gates.first_unmet(gates.Ctx(change_dir))


# --- the table --------------------------------------------------------------------------------


def test_requirement_ids_are_unique_and_owners_are_three():
    ids = [req.id for req in gates.requirements()]
    assert len(ids) == len(set(ids))
    assert {req.owner for req in gates.requirements()} == set(gates.OWNERS)
    for req in gates.requirements():
        assert req.unit in gates.UNITS
        prefix = req.id.split(".", 1)[0]
        assert prefix == ("open" if req.gate is None else req.gate)


def test_gates_are_the_lifecycle_in_order():
    assert tuple(gates.GATE_STEP[g] for g in gates.GATES) == LIFECYCLE
    assert tuple(gates.TABLE) == gates.GATES


def test_the_steps_bit_stands_last_in_its_gate():
    """Last of the gate's Worker requirements. After it come only the human's plan (3.4 П2: put in front of
    the human once the Worker says Decompose is done), what the Core does itself (3.4 П3:
    `decomposed.baseline`, the suite on the tree Decompose leaves), and the write leash last (3.4 П2) - so
    `next` names every fact of the Worker first."""
    for gate, rid in (("intake", "intake.done"), ("decomposed", "decomposed.done")):
        reqs = gates.TABLE[gate]
        at = [r.id for r in reqs].index(rid)
        assert reqs[at].bit and all(r.owner == "worker" for r in reqs[:at] if r.owner != "human"), gate
        after = [r.id for r in reqs[at + 1:]]
        leash = [r for r in after if r.endswith(gates.LEASH_REQUIREMENTS)]
        assert after[len(after) - len(leash):] == leash == [f"{gate}.phase", f"{gate}.scope"], gate
        for req in reqs[at + 1:]:
            assert req.id.endswith(gates.LEASH_REQUIREMENTS) or req.owner == "core" or req.id == "decomposed.plan"
    assert [r.id for r in gates.TABLE["decomposed"]][-4:] == [
        "decomposed.plan", "decomposed.baseline", "decomposed.phase", "decomposed.scope"]
    assert {req.id for req in gates.requirements() if req.bit} == {
        "intake.done", "specified.slice", "decomposed.done", "converged.done"  # 3.4 П5: Verify's `done`
    }


def test_the_cores_runs_follow_the_workers_facts_and_the_leash_closes_every_gate():
    """One table for 3.4 П2 and П3: the whole suite the Core runs comes after every fact of the Worker in
    its gate, and the write leash (phase, then scope) is last, judged at the moment of the record."""
    runs = {"decomposed.baseline", "implemented.suite", "converged.suite"}
    for gate, reqs in gates.TABLE.items():
        ids = [r.id for r in reqs]
        assert ids[-2:] == [f"{gate}.phase", f"{gate}.scope"], gate
        for rid in runs & set(ids):
            at = ids.index(rid)
            assert all(r.owner != "worker" for r in reqs[at + 1:-2]), (gate, ids)


def test_human_requirements_name_a_halt(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    answer = _first(builder.change_dir)
    assert answer is not None and answer.owner == "worker"


# --- the fold ---------------------------------------------------------------------------------


def _row(kind: str, act: dict) -> dict:
    return {"kind": kind, "act": act}


def test_fold_takes_gates_bits_and_verdicts_and_a_void_drops_what_follows():
    rows = [
        _row("gate", {"gate": "intake"}),
        _row("done", {"step": "specify", "unit": "system.core"}),
        _row("gate", {"gate": "analyzed"}),
        _row("decide", {"subject": "spec", "decision": "accepted"}),
        _row("gate", {"gate": "specified"}),
        _row("done", {"step": "decompose", "unit": None}),
        _row("gate", {"gate": "decomposed"}),
    ]
    state = gates.fold_rows(rows, "CHG-001")
    assert state.current == "declared" and state.last_gate == "decomposed"
    assert state.spec_verdict() is not None

    voided = gates.fold_rows(rows + [_row("decide", {"subject": "spec", "decision": "returned", "to": "specify", "void_from": "specified"})],
                             "CHG-001")
    assert voided.current == "specified"
    assert voided.bit("specify", "system.core") is None  # owner decision 4: rejection voids the Specify bits
    assert voided.bit("decompose") is None
    assert (voided.spec_verdict()["act"] or {})["decision"] == "returned"


def test_a_gap_voids_from_analyzed_and_the_acceptance_with_it():
    rows = [
        _row("gate", {"gate": g}) for g in ("intake", "analyzed")
    ] + [_row("decide", {"subject": "spec", "decision": "accepted"})] + [
        _row("gate", {"gate": g}) for g in ("specified", "decomposed", "declared", "implemented")
    ] + [_row("decide", {"subject": "routing", "decision": "returned", "to": "analyze", "void_from": "analyzed", "gap": "spec-gap"})]
    state = gates.fold_rows(rows, "CHG-001")
    assert state.current == "analyzed" and set(state.held) == {"intake"}
    assert state.spec_verdict() is None


def test_an_issue_stands_until_a_verdict_of_the_human():
    """3.4 П5 (section 2.7): any later verdict of the human answers the Worker's issue."""
    rows = [_row("issue", {"step": "implement", "task": "TASK-001", "note": "the oracle is wrong"})]
    assert gates.fold_rows(rows, "CHG-001").issue is not None
    rows.append(_row("decide", {"subject": "task:TASK-001", "decision": "cancelled", "note": "n"}))
    assert gates.fold_rows(rows, "CHG-001").issue is None


def test_fold_refuses_a_damaged_journal(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_intake().step_analyze()
    journal = builder.change_dir / "receipts.jsonl"
    journal.write_text(journal.read_text(encoding="utf-8").replace('"intake"', '"converged"'), encoding="utf-8")
    state = gates.fold(builder.change_dir)
    assert state.chain_errors and not state.held
    answer = _first(builder.change_dir)
    assert answer is not None and answer.id == "open.chain" and answer.owner == "human"


# --- E1, E5: a new Change starts at Intake -----------------------------------------------------


def test_a_new_change_is_at_intake_not_analyze(tmp_path: Path, repo_root: Path):
    """E1/E5: `next` sent a fresh Change to Analyze and `analyzed` could not apply from `normalized`."""
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root)
    builder.step_intake()
    answer = _first(builder.change_dir)
    assert answer is not None and answer.id == "intake.done" and answer.outcome.state == "missing"
    (builder.change_dir / "request.md").write_text("# Request\nno claims yet\n", encoding="utf-8")
    builder.vouch_written()  # as the Writer records it (3.4 П10)
    assert _first(builder.change_dir).id == "intake.request"
    assert gates.Ctx(builder.change_dir).state.current == "intake"


# --- the ten situations of section 1.3: one answer ----------------------------------------------


def test_every_task_declared_closes_declare(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose().step_declare()
    assert _first(builder.change_dir) is None
    assert gates.gate_errors(builder.change_dir, "declared") == []


def test_a_later_change_asks_for_the_suite_on_the_new_tree_not_for_green_again(tmp_path: Path, repo_root: Path):
    """3.4 П3 (owner's decision 5): no Green goes stale; the suite record is the tree's."""
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose().step_declare().step_implement()
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "later.py").write_text("X = 1\n", encoding="utf-8")
    ctx = gates.Ctx(builder.change_dir, state=gates.fold_rows(
        [r for r in gates.fold(builder.change_dir).rows if (r.get("act") or {}).get("gate") != "implemented"],
        "CHG-001",
    ))
    answer = gates.first_unmet(ctx, "implemented")
    assert answer is not None and answer.id == "implemented.suite" and answer.owner == "core"
    assert answer.outcome.state == "missing" and answer.outcome.act is not None


def test_an_already_green_task_with_no_delta_is_superseded_by_the_fact(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    builder.close_task("TASK-001", "superseded")
    ctx = gates.Ctx(builder.change_dir)
    assert ctx.task_state("TASK-001") == "superseded"
    answer = gates.first_unmet(ctx)
    assert answer is not None and answer.id == "declared.live"  # E6: nothing left to implement


def test_an_already_green_task_promising_a_delta_is_the_humans(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    builder.close_task("TASK-001", "superseded")
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(task.read_text(encoding="utf-8").replace("requirement_delta: none", "requirement_delta: changes"),
                    encoding="utf-8")
    builder.vouch_written()  # as the Writer records it (3.4 П10)
    answer = _first(builder.change_dir)
    assert answer is not None and answer.id == "declared.contradiction" and answer.outcome.halt == "blocked"
    assert any("--task TASK-001 --status cancelled" in (c[2] or "") for c in answer.outcome.choices)


def test_a_status_written_by_hand_closes_nothing(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(task.read_text(encoding="utf-8").replace("status: pending", "status: cancelled"), encoding="utf-8")
    ctx = gates.Ctx(builder.change_dir)
    assert ctx.task_state("TASK-001") == "pending"
    assert gates.first_unmet(ctx).id == "declared.red"


def test_a_proposed_decision_halts_every_gate(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_intake().step_analyze()
    (root / "docs" / "decisions").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "decisions" / "DEC-001.md").write_text(
        "---\nid: DEC-001\nchange: CHG-001\nstatus: proposed\ntitle: Pick one\n---\n\n# DEC-001\n", encoding="utf-8"
    )
    answer = _first(builder.change_dir)
    assert answer is not None and answer.id == "open.decisions" and answer.outcome.halt == "decision"
    assert any("--decision DEC-001 --status accepted" in (c[2] or "") for c in answer.outcome.choices)


def test_a_verify_gap_is_the_humans(tmp_path: Path, repo_root: Path):
    """3.4 П5: Verify raises a gap as an issue; `open.issues` halts for the human."""
    from tests.fixtures.change_builder import raise_issue

    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose().step_declare().step_implement()
    assert gates.first_unmet(gates.Ctx(builder.change_dir)).id == "converged.done"
    raise_issue(builder.change_dir, "spec-gap: REQ-01 lacks the banner text", task=None)
    answer = gates.first_unmet(gates.Ctx(builder.change_dir))
    assert answer is not None and answer.id == "open.issues" and answer.owner == "human"
    assert answer.outcome.state == "human" and answer.outcome.halt == "blocked"
    assert any("deltafuse return docs/changes/CHG-001 --to analyze" in (c[2] or "") for c in answer.outcome.choices)


def test_a_change_on_an_unchanged_specification_says_done_to_specify(tmp_path: Path, repo_root: Path):
    """3.4 П4: Specify is a step of every Change; with nothing changed and no expectation, no human."""
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root)
    builder.step_intake(intent="bugfix", claim_kind="constraint").step_analyze()
    builder._core_advance("analyzed")
    ctx = gates.Ctx(builder.change_dir)
    answer = gates.first_unmet(ctx)
    assert ctx.state.current == "specified" and answer.id == "specified.slice" and answer.requirement.bit
    builder.done_bit("specify", "system.core")
    assert gates.first_unmet(gates.Ctx(builder.change_dir)) is None


def test_analyze_names_routing_then_each_capability_slice(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_intake().step_analyze()
    (builder.change_dir / "routing.yaml").unlink()
    assert _first(builder.change_dir).id == "analyzed.routing"
    builder.step_analyze()
    for slice_file in (builder.change_dir / "slices").glob("*.md"):
        slice_file.unlink()
    answer = _first(builder.change_dir)
    assert answer.id == "analyzed.slices" and answer.outcome.unit == "system.core"


def test_every_task_closed_halts_for_the_human_e6(tmp_path: Path, repo_root: Path):
    """E6: the declaring gate passed while the queue said the Change could not converge."""
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    from deltafuse.core.receipts import content_digest

    task = builder.change_dir / "tasks" / "TASK-001.md"
    record(builder.change_dir, "CHG-001", "decide",
           {"subject": "task:TASK-001", "decision": "cancelled", "note": "n"},
           {task.relative_to(root).as_posix(): content_digest(task.read_bytes())}, by="human")
    answer = _first(builder.change_dir)
    assert answer is not None and answer.id == "declared.live" and answer.owner == "human"
    assert gates.gate_errors(builder.change_dir, "declared")


# --- units in order ----------------------------------------------------------------------------


def test_tasks_are_taken_in_dependency_order(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_intake().step_analyze().step_specify().step_decompose([
        {"id": "TASK-001", "slice": "system.core", "depends_on": ["TASK-002"]},
        {"id": "TASK-002", "slice": "system.core", "depends_on": []},
    ])
    ctx = gates.Ctx(builder.change_dir)
    assert list(ctx.tasks) == ["TASK-002", "TASK-001"]
    assert gates.first_unmet(ctx).outcome.unit == "TASK-002"


def test_explain_answers_every_requirement_of_a_gate(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    answers = gates.gate_answers(gates.Ctx(builder.change_dir), "declared")
    assert [a.id for a in answers][-len(gates.TABLE["declared"]):] == [r.id for r in gates.TABLE["declared"]]
    assert any(not a.ok for a in answers)


@pytest.mark.parametrize("name", ["declared", "nonsense"])
def test_gate_errors_names_the_gate(tmp_path: Path, repo_root: Path, name: str):
    root = _product(tmp_path, repo_root)
    builder = MockChangeBuilder(root).step_through_decompose()
    found = gates.gate_errors(builder.change_dir, name)
    if name == "nonsense":
        assert found and "unknown gate" in found[0]
    else:
        assert any("TASK-001" in e for e in found)


def test_no_gate_reads_intent(repo_root: Path):
    """3.4 П4 (section 2.5): `intent` is a label for people - the gates, the protocol and fsm do not read it."""
    import re

    for module in ("gates.py", "protocol.py", "fsm.py"):
        source = (repo_root / "src" / "deltafuse" / "core" / module).read_text(encoding="utf-8")
        code = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
        assert not [line for line in code if re.search(r"""\.intent\b|["']intent["']""", line)], module
