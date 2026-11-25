"""E2E: a Change driven by `next` and `done` alone, with the human's `decide` where `next` halts.

3.4 П9: the Worker's lifecycle commands are `next` and `done`; everything else it runs writes
content (`artifact write`, `evidence`). Each `done` exits 0 unless a refusal is planned, the gates
land in the journal in order, and the converged Change goes to the archive.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deltafuse.cli import main
from deltafuse.core.installer import install
from deltafuse.core.receipts import records
from tests.fixtures.change_builder import MockChangeBuilder, record_green_attempt


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = main([*argv, "--json"])
    out, _ = capsys.readouterr()
    return code, json.loads(out)


def _spec_delta(builder: MockChangeBuilder) -> None:
    (builder.change_dir / "spec-delta.md").write_text(
        f"---\nchange: {builder.change_id}\n"
        "---\n\n## system.core\n\nDetails\n",
        encoding="utf-8",
    )
    builder.vouch_written()  # as the Writer records it (3.4 П10)


def _up_to_specify(tmp_path: Path, repo_root: Path, capsys, change_id: str = "CHG-950") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title="next and done").step_intake()
    change = builder.change_dir.as_posix()

    code, data = _cli(capsys, "next", str(tmp_path))
    assert (code, data["requirement"]["id"]) == (0, "intake.done")  # E5: Intake is named
    code, data = _cli(capsys, "done", change)
    assert code == 0 and data["recorded"] == ["done intake", "gate intake"]
    assert data["requirement"]["id"] == "analyzed.routing"

    builder.step_analyze()  # routing, slices; the fixture records nothing after Intake
    code, data = _cli(capsys, "done", change)
    assert code == 0 and data["recorded"] == ["gate analyzed"]
    assert (data["requirement"]["id"], data["requirement"]["unit"]) == ("specified.slice", "system.core")
    return builder


def test_done_exits_1_on_errors_and_on_a_human_halt_and_records_nothing(tmp_path: Path, repo_root: Path, capsys):
    builder = _up_to_specify(tmp_path, repo_root, capsys, "CHG-951")
    change = builder.change_dir.as_posix()
    _spec_delta(builder)
    before = len(records(builder.change_dir))
    _cli(capsys, "done", change)  # the slice's bit
    code, data = _cli(capsys, "done", change)
    assert code == 1 and data["recorded"] == [] and data["requirement"]["owner"] == "human"
    (builder.change_dir / "spec-delta.md").write_text("not frontmatter\n", encoding="utf-8")
    code, data = _cli(capsys, "done", change)
    assert code == 1 and data["recorded"] == [] and data["errors"]
    assert len(records(builder.change_dir)) == before + 1


def test_an_issue_on_a_task_needs_a_green_attempt_and_halts_for_the_human(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-952").step_through_decompose().step_declare()
    builder._core_advance("declared")
    change = builder.change_dir.as_posix()
    assert main(["issue", change, "--task", "TASK-001", "--note", "the oracle cannot pass"]) == 1
    assert "Green attempt" in capsys.readouterr().err
    record_green_attempt(builder.change_dir, "TASK-001")
    assert main(["issue", change, "--task", "TASK-001", "--note", "the oracle cannot pass"]) == 0
    capsys.readouterr()
    code, data = _cli(capsys, "next", change)
    assert code == 1 and data["requirement"]["id"] == "open.issues" and data["halt"]["kind"] == "blocked"
    assert any("--to declare --task TASK-001" in (c["command"] or "") for c in data["halt"]["choices"])


@pytest.mark.parametrize("where", ["no-change", "pin"])
def test_done_exits_2_when_it_cannot_move_the_change(tmp_path: Path, repo_root: Path, capsys, where: str):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-953").step_intake()
    if where == "no-change":
        assert main(["done", str(tmp_path / "docs" / "changes" / "CHG-999")]) == 2
    else:
        (tmp_path / ".deltafuse" / "transitions.jsonl").write_text("", encoding="utf-8")
        assert main(["done", builder.change_dir.as_posix()]) == 2


def test_the_bench_reads_a_done_refusal_by_its_owner():
    """A refusal that stopped at the human's requirement is a wait, not the model's retry."""
    from deltafuse.bench.journal import collect_attempts, waits_for_human

    human = {"cmd": "done", "ok": False, "owner": "human", "gate": "specified", "errors": []}
    worker = {"cmd": "done", "ok": False, "owner": "worker", "gate": "declared", "errors": ["red"]}
    assert waits_for_human(human) and not waits_for_human(worker)
    collected = collect_attempts([human, worker, {"cmd": "done", "ok": True, "gate": "declared"}])
    assert collected["human_waits"] == 1 and collected["retries"]["check_gate"] == 1


# --- the lifecycle driven by `next` and `done` (section 7) -------------------------------------

from tests.fixtures.lifecycle_driver import CONTENT, LIFECYCLE, Driver, Plan, Task, product  # noqa: E402

GATE_ORDER = ("intake", "analyzed", "specified", "decomposed", "declared", "implemented", "converged")


def _archived(root: Path, change: str) -> Path:
    [found] = (root / "docs" / "archive" / "changes").glob(f"*-{change}")
    return found


def _gates(change_dir: Path) -> list[dict]:
    return [r["act"] for r in records(change_dir) if r["kind"] == "gate"]


def _ends_archived(driver: Driver, final: dict, *, converged: bool = True) -> Path:
    """The common end: the Change is in the archive, `next` answers done with exit 0, the lifecycle
    moved by `next`, `done` and the halts' own commands only, every gate in its turn."""
    assert final["halt"]["kind"] == "done" and final["change"] is None, final
    assert driver.next()[0] == 0
    assert not driver.change.exists()
    archived = _archived(driver.root, driver.plan.change)
    kinds = {argv[0] for argv in driver.commands}
    assert kinds <= set(LIFECYCLE) | set(CONTENT), kinds
    assert all(argv[0] != "decide" or "--json" not in argv for argv in driver.commands)
    seq = [GATE_ORDER.index(act["gate"]) for act in _gates(archived)]
    assert seq[0] == 0 and (seq[-1] == len(GATE_ORDER) - 1 or not converged)
    assert all(b <= a + 1 for a, b in zip(seq, seq[1:])), seq  # in turn; back only after a void
    return archived


def test_a_feature_goes_from_intake_to_the_archive_in_nine_dones(tmp_path: Path):
    """1 slice, 2 tasks: `done` ten times in one form, against 16 commands in 14 forms in 3.3."""
    root = product(tmp_path / "p")
    plan = Plan("CHG-960", tasks=[Task("TASK-001", "ADD = True"), Task("TASK-002", "MUL = True", depends_on=["TASK-001"])],
                answers={"spec": ["accept-spec:CHG-960"]})
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    # 3.4 П3: nine - Verify writes nothing (3.4 П5: it says `done`); the suite record of `implemented` stands
    assert driver.done_calls == 9 and driver.done_exits == [0] * 9, driver.done_exits
    assert [a["gate"] for a in _gates(archived)] == list(GATE_ORDER)
    decides = [argv for argv in driver.commands if argv[0] == "decide"]
    assert decides == [["decide", f"docs/changes/CHG-960", "--spec", "--status", "accepted"]]


def test_a_bugfix_on_an_unchanged_specification_passes_specify_without_the_human(tmp_path: Path):
    """3.4 П4: Specify is a step of every Change - one `done` per slice, nothing written; with an empty
    difference and no claim that expects a new behaviour the `specified` gate needs no human."""
    root = product(tmp_path / "p")
    plan = Plan("CHG-961", intent="bugfix", spec_change=False, claim_kind="constraint",
                tasks=[Task("TASK-001", "FIX = True", delta="none")])
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    assert driver.spec_passes == 1 and not (archived / "spec-delta.md").exists()
    assert [a for a in _gates(archived) if a["gate"] == "specified"]
    assert not [argv for argv in driver.commands if argv[0] == "decide"]  # no Human Gate to pass
    assert set(driver.done_exits) == {0}


def test_an_expectation_with_an_unchanged_specification_asks_the_human_once(tmp_path: Path):
    """The lead's amendment to П4 question 1: the same Change whose claim expects a new behaviour stops at
    the `spec` halt, which names the claim; the human accepts that the requirements do not change."""
    root = product(tmp_path / "p")
    plan = Plan("CHG-967", intent="refactor", spec_change=False, tasks=[Task("TASK-001", "FIX = True", delta="none")],
                answers={"spec": ["accept-spec:CHG-967"]})
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    assert driver.halts == [{"kind": "spec", "requirement": "specified.verdict"}]
    verdicts = [r["act"] for r in records(archived) if r["kind"] == "decide"]
    assert [(v["subject"], v["decision"], v["delta"]) for v in verdicts] == [("spec", "accepted", {})]
    assert not (archived / "spec-delta.md").exists()


def test_a_rejected_specification_is_specified_again_and_then_accepted(tmp_path: Path):
    root = product(tmp_path / "p")
    plan = Plan("CHG-962", answers={"spec": ["return-specify", "accept-spec:CHG-962"]})
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    assert driver.spec_passes == 2  # decision 4: the rejection voided the slice's Specify
    verdicts = [r["act"] for r in records(archived) if r["kind"] == "decide"]
    assert [v["decision"] for v in verdicts] == ["returned", "accepted"] and verdicts[0]["void_from"] == "specified"
    # 3.4 П5: the second pass adds REQ-03, which no task carries yet - `decomposed.delta` refuses once, the Worker
    # gives the task the section
    assert driver.done_exits.count(1) == 1 and set(driver.done_exits) == {0, 1}


def test_a_blocked_task_is_reopened_declared_and_implemented_again(tmp_path: Path):
    root = product(tmp_path / "p")
    plan = Plan("CHG-963", blocked_once={"TASK-001"},
                answers={"spec": ["accept-spec:CHG-963"], "open.issues": ["return-declare:TASK-001"]})
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    assert ["issue", str(driver.change), "--task", "TASK-001", "--note", "TASK-001: the declared oracle cannot pass"] \
        in driver.commands
    assert any(h["requirement"] == "open.issues" for h in driver.halts)
    gates = [a["gate"] for a in _gates(archived)]
    assert gates.count("declared") == 2  # the return voided `declared` (section 3.5)
    assert not (archived / "reopened").exists()  # 3.4 П5: nothing is moved; the record says what no longer counts


def test_a_verify_gap_goes_back_to_analyze_and_converges_after(tmp_path: Path):
    root = product(tmp_path / "p")
    # 3.4 П5: Verify raises the gap as an issue; the human returns the Change to Analyze.
    plan = Plan("CHG-964", issues={"converged.done": "spec-gap: REQ-02 lacks the banner text"},
                answers={"spec": ["accept-spec:CHG-964"], "open.issues": ["return-analyze"]})
    driver = Driver(root, plan)
    archived = _ends_archived(driver, driver.run())
    assert driver.verify_passes == 2 and driver.spec_passes == 2
    gates = [a["gate"] for a in _gates(archived)]
    assert gates.count("analyzed") == 2 and gates.count("converged") == 1
    # The one refusal is the planned stop at the human's gap: owner human, exit 1.
    assert driver.done_exits.count(1) == 1


def test_every_task_closed_halts_and_the_human_closes_the_change_e6(tmp_path: Path):
    """E6: the declaring gate passed while the queue said the Change could not converge. Now
    `declared.live` halts, and the human's `--close` takes the Change to the archive."""
    root = product(tmp_path / "p", already_met=["DONE = True"])
    plan = Plan("CHG-965", intent="bugfix", spec_change=False, claim_kind="constraint",
                tasks=[Task("TASK-001", "DONE = True", delta="none")], answers={"declared.live": ["close-not-reproduced"]})
    driver = Driver(root, plan)
    final = driver.run()
    assert any(h["requirement"] == "declared.live" for h in driver.halts)
    archived = _ends_archived(driver, final, converged=False)
    assert [a["gate"] for a in _gates(archived)][-1] == "decomposed"  # `declared` never recorded: closed there
    closes = [r["act"] for r in records(archived) if r["kind"] == "decide" and r["act"].get("subject") == "change"]
    assert closes and closes[0]["reason"] == "not-reproduced"
    assert [r["act"]["reason"] for r in records(archived) if r["kind"] == "archive"] == ["not-reproduced"]


def test_a_new_change_is_at_intake_e1_e5(tmp_path: Path):
    """E5: Intake is named for a new Change; E1: nothing records `analyzed` before Intake closes."""
    root = product(tmp_path / "p")
    driver = Driver(root, Plan("CHG-966"))
    assert driver.cli("new", root, "CHG-966")[0] == 0
    code, data = driver.next()
    assert (code, data["gate"], data["requirement"]["id"]) == (0, "intake", "intake.request")
    code, data = driver.done()  # nothing to record yet: work ahead, exit 0
    assert code == 0 and data["recorded"] == [] and data["requirement"]["id"] == "intake.request"
    assert _gates(driver.change) == []
