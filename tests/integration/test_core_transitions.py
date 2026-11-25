"""DF3-004: Core-owned lifecycle records.

3.4 П9: the Core records a gate when its requirements hold (`deltafuse done`, or the human's
acceptance), one record per act; the Change's position is folded from its journal. `advance`,
`state` and the stored statuses they wrote are gone.
"""

from __future__ import annotations

from deltafuse.core.decide import return_change

from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core.fsm import check_gate
from deltafuse.core.gates import Ctx, fold
from deltafuse.core.installer import install
from deltafuse.core.protocol import done, explain, next_payload
from tests.fixtures.change_builder import MockChangeBuilder, flat_records, record_red

GATE = "analyzed"


def _builder(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Transitions")


def _analyze_ready(
    tmp_path: Path, repo_root: Path, change_id: str, intent: str = "feature"
) -> MockChangeBuilder:
    """Change with all Analyze artifacts, Intake recorded, `analyzed` not yet.

    The builder records `specified` with no verdict; with the specification unchanged every later gate
    holds whatever `intent` says (3.4 П4: a label no gate reads)."""
    builder = _builder(tmp_path, repo_root, change_id)
    builder.step_intake(intent=intent).step_analyze()
    return builder


def _write_status(change_dir: Path, status: str) -> None:
    path = change_dir / "change.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["status"] = status
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _drop_status(change_dir: Path) -> None:
    path = change_dir / "change.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.pop("status", None)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _refused_for_the_status(change_dir: Path) -> None:
    """3.4 П9: change.yaml holds no status; 3.4 П10: one written by hand is a hand edit of the package
    (`open.package`: its bytes are not the ones its last write recorded), and `done` records nothing over it."""
    data, code = done(change_dir)
    assert code == 1 and data["recorded"] == [] and data["requirement"]["id"] == "open.package"
    said = [*data["errors"], data.get("instruction") or ""]  # past its step, the human's halt says it
    assert any("change.yaml was written by hand" in e for e in said), data


def _gates(change_dir: Path) -> list[str]:
    return [r["gate"] for r in flat_records(change_dir) if r["kind"] == "gate"]


def test_converged_content_does_not_record_converged_out_of_turn(tmp_path: Path, repo_root: Path):
    """Even with every converged artifact on disk, the gates are recorded in their order."""
    builder = _builder(tmp_path, repo_root, "CHG-410")
    builder.step_intake().step_analyze().step_specify().step_decompose()
    (builder.change_dir / "verification.md").write_text("# V\n\n- Outcome: `converged`\n", encoding="utf-8")
    _write_status(builder.change_dir, "converged")
    _refused_for_the_status(builder.change_dir)
    _drop_status(builder.change_dir)

    data, code = done(builder.change_dir)
    assert data["recorded"] == [] and data["requirement"]["id"] == "declared.red"
    assert fold(builder.change_dir).last_gate == "decomposed"


def test_done_records_the_gate_with_its_tree(tmp_path: Path, repo_root: Path):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-411")

    data, code = done(builder.change_dir)

    assert code == 0 and data["recorded"] == ["gate analyzed"]
    last = flat_records(builder.change_dir)[-1]
    assert (last["kind"], last["gate"]) == ("gate", "analyzed") and isinstance(last.get("tree"), dict)
    assert "analyzed.coverage" in last["held"]
    assert fold(builder.change_dir).chain_errors == []


def test_a_hand_edited_status_moves_nothing(tmp_path: Path, repo_root: Path):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-412")
    assert done(builder.change_dir)[0]["recorded"] == ["gate analyzed"]

    # The Worker hand-edits its own progress: no record backs this status.
    _write_status(builder.change_dir, "implemented")
    # `next` reads the Change's position from its records, not from change.yaml; the edit of a file whose
    # step is closed (3.4 П10) is the human's to undo.
    data = next_payload(tmp_path)[0]
    assert data["gate"] == "specified" and data["halt"]["kind"] == "blocked", data
    assert "change.yaml was written by hand" in data["instruction"]
    _drop_status(builder.change_dir)
    data = next_payload(tmp_path)[0]
    assert data["halt"] is None and data["gate"] == "specified"


def test_full_analyze_cycle_records_and_hands_off_to_specify(tmp_path: Path, repo_root: Path, capsys):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-414")

    assert main(["done", str(builder.change_dir)]) == 0
    assert main(["next", str(builder.change_dir), "--explain"]) == 0
    out, _ = capsys.readouterr()
    assert "gate analyzed: recorded" in out
    assert fold(builder.change_dir).last_gate == "analyzed"
    assert next_payload(tmp_path)[0]["skill"] == "specify"


@pytest.mark.parametrize("status", ["analyzed", "specified", "declared", "implemented", "converged"])
def test_a_hand_set_status_without_records_is_at_intake(tmp_path: Path, repo_root: Path, status: str):
    """V3-FIX-009, 3.4 П9: a status with no record behind it is no state; the Change is where its
    records leave it - here at Intake - and `done` records Intake first."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-900")
    (builder.change_dir / "receipts.jsonl").unlink()
    _write_status(builder.change_dir, status)

    assert fold(builder.change_dir).current == "intake"
    assert next_payload(builder.change_dir)[0]["gate"] == "intake"
    assert any("change.yaml was written by hand" in e for e in check_gate(builder.change_dir, "intake"))
    _refused_for_the_status(builder.change_dir)
    _drop_status(builder.change_dir)
    builder.vouch_written()  # the journal is gone: the Writer's records of the files, again
    assert check_gate(builder.change_dir, "intake") == []
    data, _ = done(builder.change_dir)
    assert data["recorded"][:2] == ["done intake", "gate intake"]


def test_a_partial_record_chain_does_not_satisfy_a_hand_set_status(tmp_path: Path, repo_root: Path):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-950")
    done(builder.change_dir)  # analyzed
    _write_status(builder.change_dir, "converged")

    from deltafuse.core.archiver import ArchivalError, archive_change

    # The archive reads the records: `converged` is not among them.
    with pytest.raises(ArchivalError, match="converged` gate is not recorded"):
        archive_change(builder.change_dir)
    # `done` goes on from the records (Specify's first slice), never from the status.
    assert not any(r.startswith(("gate", "archive")) for r in done(builder.change_dir)[0]["recorded"])
    assert fold(builder.change_dir).last_gate == "analyzed" and builder.change_dir.is_dir()


def test_the_red_declares_the_task_and_no_status_command_is_left(tmp_path: Path, repo_root: Path, capsys):
    """V3-FIX-010 asked `deltafuse state` to journal a task status; 3.4 П9 computes it - the Red
    the Core recorded declares the task - and `state` is gone with the status."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-960", intent="bugfix")
    builder.step_decompose()
    assert Ctx(builder.change_dir).task_state("TASK-001") == "pending"
    record_red(builder.change_dir)
    assert Ctx(builder.change_dir).task_state("TASK-001") == "declared"
    for command in ("state", "advance", "check-gate", "coverage", "archive"):
        with pytest.raises(SystemExit):
            main([command, str(builder.change_dir)])
    capsys.readouterr()


def test_a_refused_done_is_reported_not_raised(tmp_path: Path, repo_root: Path, capsys):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-419")
    (builder.change_dir / "request.md").unlink()
    assert main(["done", str(builder.change_dir)]) == 1
    out, _ = capsys.readouterr()
    assert "error:" in out and "request.md" in out


def test_a_gate_out_of_turn_is_ahead_and_not_recorded(tmp_path: Path, repo_root: Path):
    """The same run: `check-gate implemented` on a Change at 'decomposed' read "passed". 3.4 П9:
    `next --explain` shows that gate ahead, and `done` records only the current one."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-963", intent="bugfix")
    builder.step_decompose()

    gates_now = {g["gate"]: g for g in explain(builder.change_dir)["gates"]}
    assert gates_now["declared"]["current"] and not gates_now["implemented"]["current"]
    assert not gates_now["implemented"]["recorded"] and gates_now["analyzed"]["recorded"]
    assert check_gate(builder.change_dir, "implemented")
    assert done(builder.change_dir)[0]["recorded"] == []


def test_the_declared_gate_is_recorded_from_decomposed(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T111852Z: every task declared, the gate passing, the transition still failed
    on 'decomposed' -> 'declared'. 3.4 П9: the Red declares the task and `done` records the gate."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-964", intent="bugfix")
    builder.step_decompose()
    builder.step_declare()
    assert fold(builder.change_dir).last_gate == "decomposed"

    data, code = done(builder.change_dir)
    assert code == 0 and data["recorded"] == ["gate declared"]
    assert fold(builder.change_dir).chain_errors == []


def test_the_human_finds_a_task_by_its_frontmatter_id(tmp_path: Path, repo_root: Path):
    """The decompose skill allows TASK-NNN-<slug>.md with id TASK-NNN, and `next` names the task by
    that id; the Core looked only for TASK-NNN.md (q0 run 20260921T111852Z)."""
    from deltafuse.core.decide import DecideError, apply_decision, return_change

    builder = _analyze_ready(tmp_path, repo_root, "CHG-965")
    builder.step_decompose()
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.rename(task.with_name("TASK-001-penalty-config.md"))

    result = apply_decision(builder.change_dir, status="cancelled", task="TASK-001", note="not needed")
    assert result["task"] == "TASK-001"
    assert flat_records(builder.change_dir)[-1]["subject"] == "task:TASK-001"
    with pytest.raises(DecideError, match="known task ids: TASK-001"):
        apply_decision(builder.change_dir, status="cancelled", task="TASK-009", note="not needed")


def test_done_with_nothing_new_records_nothing(tmp_path: Path, repo_root: Path):
    """q0 run M03 20260921T215701Z re-sent a status the task already had and was refused; nothing
    needs to happen, and nothing is journaled."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-967", intent="bugfix")
    builder.step_decompose()
    record_red(builder.change_dir)
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]
    before = len(flat_records(builder.change_dir))
    data, code = done(builder.change_dir)
    assert code == 0 and data["recorded"] == []
    assert len(flat_records(builder.change_dir)) == before


def test_a_rejected_spec_returns_to_analyzed_with_a_receipt(tmp_path: Path, repo_root: Path):
    """Roadmap item 1: `decide --spec rejected` rewrote change.yaml to 'analyzed' with no receipt;
    every other Core write has one."""
    from deltafuse.core.decide import apply_decision

    builder = _analyze_ready(tmp_path, repo_root, "CHG-968")
    builder._core_advance("analyzed")
    (builder.change_dir / "spec-delta.md").write_text(
        "---\nchange: CHG-968\n"
        "---\n\n## system.core\n\nSpec.\n",
        encoding="utf-8",
    )
    builder.specify_slices()  # 3.4 П9: the Human Gate answers once every slice is specified

    result = return_change(builder.change_dir, to="specify", note="the specification is wrong")
    assert result["change_status"] == "analyzed"
    receipt = flat_records(builder.change_dir)[-1]
    # 3.4 П9: the verdict's one record voids `specified` on; no status is written.
    assert (receipt["kind"], receipt["subject"], receipt["decision"]) == ("decide", "spec", "returned")
    assert receipt["void_from"] == "specified" and receipt["to"] == "specify"
    assert fold(builder.change_dir).chain_errors == []
