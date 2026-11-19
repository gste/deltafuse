"""DF3-004: Core-owned lifecycle transitions and receipts."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.queue import build_work_queue, select_next
from deltafuse.core.transitions import (
    TransitionError,
    advance_change,
    receipt_mismatch,
)
from tests.fixtures.change_builder import MockChangeBuilder, flat_records, record_red

GATE = "analyzed"


def _builder(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Transitions")


def _analyze_ready(
    tmp_path: Path, repo_root: Path, change_id: str, intent: str = "feature"
) -> MockChangeBuilder:
    """Change with all Analyze artifacts, status still Worker-held 'analyzing'.

    `intent="bugfix"` for a walk that skips Specify: every gate from `decomposed` on asks for
    the accepted specification otherwise (audit 2026-11, FL-1)."""
    builder = _builder(tmp_path, repo_root, change_id)
    builder.step_intake(intent=intent).step_analyze()
    builder._update_change_yaml({"status": "analyzing"})
    return builder


def _read_status(change_dir: Path) -> str:
    data = yaml.safe_load((change_dir / "change.yaml").read_text(encoding="utf-8"))
    return data["status"]


def _write_status(change_dir: Path, status: str) -> None:
    path = change_dir / "change.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["status"] = status
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_status_jump_normalized_to_converged_is_rejected(
    tmp_path: Path, repo_root: Path
):
    """Even with hand-crafted converged artifacts, the transition table
    rejects the jump."""
    builder = _builder(tmp_path, repo_root, "CHG-410")
    (
        builder.step_intake()
        .step_analyze()
        .step_specify()
        .step_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    _write_status(builder.change_dir, "normalized")

    # Either the package validation or the transition table rejects the jump.
    with pytest.raises(TransitionError, match="cannot apply|Status mismatch"):
        advance_change(builder.change_dir, "converged")


def test_advance_records_receipt_that_matches_change_status(
    tmp_path: Path, repo_root: Path
):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-411")

    result = advance_change(builder.change_dir, GATE)

    assert result["ok"] is True
    assert result["from"] == "analyzing"
    assert result["to"] == "analyzed"
    assert _read_status(builder.change_dir) == "analyzed"
    last = flat_records(builder.change_dir)[-1]
    assert last is not None and last["digest"] == result["receipt"]
    assert receipt_mismatch(tmp_path, builder.change_dir) is None


def test_hand_edited_status_without_receipt_halts_the_queue(
    tmp_path: Path, repo_root: Path
):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-412")
    result = advance_change(builder.change_dir, GATE)
    assert result["to"] == "analyzed"

    # The Worker hand-edits its own progress: no receipt backs this status.
    _write_status(builder.change_dir, "specified")
    assert receipt_mismatch(tmp_path, builder.change_dir) is not None

    # 3.4 П9: `next` reads the Change's position from its records, not from change.yaml: the
    # hand-written status moves nothing - the Change is where its last gate left it.
    queue = build_work_queue(tmp_path)
    assert not queue.blocked and queue.ready[0].gate == "specified"


def test_crash_between_receipt_and_status_write_is_resumable(
    tmp_path: Path, repo_root: Path
):
    """The receipt is the source of truth: a lost change.yaml write is
    completed by the next advance instead of leaving a half transition."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-413")
    first = advance_change(builder.change_dir, GATE)

    # Simulate the crash: the journal entry survived, the status write did not.
    _write_status(builder.change_dir, first["from"])

    resumed = advance_change(builder.change_dir, GATE)
    assert resumed["ok"] is True and resumed["to"] == "analyzed"
    # The same transition completes; the original receipt stays valid.
    assert resumed["receipt"] == first["receipt"]
    assert _read_status(builder.change_dir) == "analyzed"


def test_full_analyze_cycle_advances_and_hands_off_to_specify(
    tmp_path: Path, repo_root: Path
):
    builder = _analyze_ready(tmp_path, repo_root, "CHG-414")

    assert main(["advance", str(builder.change_dir), "--gate", GATE]) == 0
    assert main(["check-gate", str(builder.change_dir), "--gate", GATE]) == 0

    assert _read_status(builder.change_dir) == "analyzed"
    item = select_next(build_work_queue(tmp_path))
    assert item is not None and item.skill == "specify"

def test_hand_set_advanced_status_is_rejected_in_every_state(
    tmp_path: Path, repo_root: Path
):
    """V3-FIX-009: a hand-edited status without receipts halts `next`,
    `check-gate`, `advance` and `archive` for every advanced state."""
    hand_statuses = [
        "analyzing",
        "analyzed",
        "specification-proposed",
        "specified",
        "decomposed",
        "declaring",
        "declared",
        "implementing",
        "implemented",
        "verifying",
        "converged",
    ]
    for status in hand_statuses:
        builder = _analyze_ready(tmp_path, repo_root, f"CHG-{900 + hand_statuses.index(status)}")
        # start from a pristine normalized package
        _write_status(builder.change_dir, "normalized")
        (builder.change_dir / "receipts.jsonl").unlink(missing_ok=True)
        _write_status(builder.change_dir, status)

        assert receipt_mismatch(tmp_path, builder.change_dir) is not None, status
        # 3.4 П9: `next` answers from the records (none: Intake), never from the hand-set status.
        queue = build_work_queue(tmp_path, only_change=builder.change_dir)
        assert queue.ready and queue.ready[0].gate == "intake", status
        with pytest.raises(TransitionError, match="chain invalid"):
            advance_change(builder.change_dir, "intake")
        # 3.4 П9: the gate table reads no status - only Intake's own requirement (its `done`) is open.
        assert check_gate(builder.change_dir, "intake") == [], status


def test_partial_receipt_chain_does_not_satisfy_advanced_status(
    tmp_path: Path, repo_root: Path
):
    """V3-FIX-009: receipts must cover the whole chain, not just the last gate."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-950")
    advance_change(builder.change_dir, GATE)  # analyzed
    _write_status(builder.change_dir, "converged")

    assert receipt_mismatch(tmp_path, builder.change_dir) is not None
    with pytest.raises(TransitionError, match="chain invalid"):
        advance_change(builder.change_dir, "converged")
    from deltafuse.core.archiver import ArchivalError, archive_change

    # 3.4 П9: the archive reads the records: `converged` is not among them.
    with pytest.raises(ArchivalError, match="converged` gate is not recorded"):
        archive_change(builder.change_dir, repo_root=tmp_path)

def test_state_command_writes_core_owned_task_status(
    tmp_path: Path, repo_root: Path
):
    """V3-FIX-010: `deltafuse state` journals the task status write and
    rejects disallowed transitions."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-960")
    result = advance_change(builder.change_dir, GATE)
    assert result["to"] == "analyzed"
    builder.step_decompose()  # creates TASK-001, Core-advanced to decomposed

    # declare step: pending -> declared via the Core
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    text = task_file.read_text(encoding="utf-8")
    assert "status: pending" in text
    record_red(builder.change_dir)  # `declared` needs the task's Red (audit 3, A-13)
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    assert "status: declared" in task_file.read_text(encoding="utf-8")

    # disallowed jump is rejected
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "verified"]) == 1

    # slice writes
    assert main(["state", str(builder.change_dir), "--slice", "SLICE-01", "--status", "specified"]) == 0

    # Change-level in-flight status through the Core, from analyzed. Proposing
    # hands the spec to the Human Gate, so the machine checks of the specified
    # gate must pass first: without spec-delta.md there is nothing to propose.
    builder2 = _analyze_ready(tmp_path, repo_root, "CHG-961")
    advance_change(builder2.change_dir, GATE)
    assert main(["state", str(builder2.change_dir), "--change", "--status", "specification-proposed"]) == 1
    assert _read_status(builder2.change_dir) == "analyzed"
    (builder2.change_dir / "spec-delta.md").write_text(
        "---\nchange: CHG-961\nstatus: proposed\nslices: [SLICE-01]\n"
        "added: []\nmodified: []\nremoved: []\n---\n\n# Spec\n",
        encoding="utf-8",
    )
    assert main(["state", str(builder2.change_dir), "--change", "--status", "specification-proposed"]) == 0
    assert _read_status(builder2.change_dir) == "specification-proposed"

    # receipt-backed statuses stay Core-gated
    assert main(["state", str(builder2.change_dir), "--change", "--status", "implemented"]) == 1


def test_cli_advance_failure_is_reported_not_raised(tmp_path: Path, repo_root: Path, capsys):
    """_main re-imported TransitionError inside the `state` branch, which made
    the name local to the whole function: the `advance` branch then raised
    UnboundLocalError on any refused gate instead of returning 1."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-419")
    assert main(["advance", str(builder.change_dir), "--gate", "specified"]) == 1
    _, err = capsys.readouterr()
    assert "advance failed" in err


def test_task_status_cannot_run_ahead_of_its_change(tmp_path: Path, repo_root: Path, capsys):
    """q0 run 20260921T081038Z: both tasks reached 'implemented' through
    `deltafuse state` while the Change sat at 'decomposed'."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-962")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()
    task_file = builder.change_dir / "tasks" / "TASK-001.md"

    record_red(builder.change_dir)  # `declared` needs the task's Red (audit 3, A-13)
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    capsys.readouterr()
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "implementing"]) == 1
    _, err = capsys.readouterr()
    assert "may not run ahead of its Change" in err
    assert "'declaring' gate" in err
    assert "status: declared" in task_file.read_text(encoding="utf-8")

    builder.step_declare()
    builder._core_advance("declaring")
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "implementing"]) == 0
    assert "status: implementing" in task_file.read_text(encoding="utf-8")


def test_check_gate_reports_a_gate_out_of_turn(tmp_path: Path, repo_root: Path, capsys):
    """The same run: `check-gate implemented` on a Change at 'decomposed' read
    "passed", and advance refused it a second later."""
    from deltafuse.core.transitions import gate_order_errors

    builder = _analyze_ready(tmp_path, repo_root, "CHG-963")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()

    errors = gate_order_errors(builder.change_dir, "implemented")
    assert errors and "not this Change's turn" in errors[0]
    assert gate_order_errors(builder.change_dir, "declaring") == []
    # A gate already passed is not an ordering error: re-checking stays allowed.
    assert gate_order_errors(builder.change_dir, "analyzed") == []

    assert main(["check-gate", str(builder.change_dir), "--gate", "implemented"]) != 0
    out, err = capsys.readouterr()
    assert "not this Change's turn" in out + err


def test_declaring_gate_closes_from_decomposed(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T111852Z: every task declared and `check-gate declaring`
    passing, `advance --gate declaring` still failed on 'decomposed' ->
    'declared'. No command writes 'declaring' to a Change; a fixture that did
    hid the dead end."""
    from deltafuse.core.transitions import receipt_chain_errors

    builder = _analyze_ready(tmp_path, repo_root, "CHG-964", intent="bugfix")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()
    record_red(builder.change_dir)  # `declared` needs the task's Red (audit 3, A-13)
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    builder.step_declare()
    assert _read_status(builder.change_dir) == "decomposed"

    result = advance_change(builder.change_dir, "declaring")
    assert (result["from"], result["to"]) == ("decomposed", "declared")
    assert receipt_chain_errors(tmp_path, builder.change_dir) == []


def test_every_gate_start_reaches_its_target():
    """GATE_ALLOWED_FROM said a gate may close from a status the transition
    table could not leave for the gate's target. The known exceptions are
    listed with their reason; a new one fails here instead of in a run."""
    from deltafuse.core.transitions import GATE_ALLOWED_FROM, GATE_TARGETS, _gate_reachable

    known_open = {
        ("analyzed", "normalized"): "the intake gate always runs first",
    }
    unreachable = {
        (gate, start)
        for gate, starts in GATE_ALLOWED_FROM.items()
        for start in starts
        if start != GATE_TARGETS[gate] and not _gate_reachable(start, GATE_TARGETS[gate])
    }
    assert unreachable == set(known_open)
    for gate, start in (("declaring", "decomposed"), ("implemented", "declared"), ("converged", "implemented")):
        assert _gate_reachable(start, GATE_TARGETS[gate]), (gate, start)


def test_state_finds_a_task_by_its_frontmatter_id(tmp_path: Path, repo_root: Path, capsys):
    """The decompose skill allows TASK-NNN-<slug>.md with id TASK-NNN, and
    `next` names the task by that id; `state` looked only for TASK-NNN.md
    (q0 run 20260921T111852Z)."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-965")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()
    task = builder.change_dir / "tasks" / "TASK-001.md"
    slug = task.with_name("TASK-001-penalty-config.md")
    task.rename(slug)

    record_red(builder.change_dir)  # `declared` needs the task's Red (audit 3, A-13)
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    assert "status: declared" in slug.read_text(encoding="utf-8")
    receipt = flat_records(builder.change_dir)[-1]
    assert receipt["id"] == "TASK-001"
    assert list(receipt["paths"]) == [f"docs/changes/CHG-965/tasks/TASK-001-penalty-config.md"]
    capsys.readouterr()

    assert main(["state", str(builder.change_dir), "--task", "TASK-009", "--status", "declared"]) == 1
    _, err = capsys.readouterr()
    assert "known task ids: TASK-001" in err


def test_a_task_status_receipt_is_not_resumed_as_an_advance(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T130115Z: `state` moved a task 'declared' -> 'implemented'
    with the Change at 'declared'. The next `advance` read that receipt as an
    unfinished transition, wrote the Change 'implemented' with no gate and
    crashed on the missing 'gate' key."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-966", intent="bugfix")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()
    builder.step_declare()
    advance_change(builder.change_dir, "declaring")
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "implemented"]) == 0

    with pytest.raises(TransitionError, match="gate 'implemented' failed"):
        advance_change(builder.change_dir, "implemented")
    assert _read_status(builder.change_dir) == "declared"


def test_asking_for_the_status_a_task_already_has_is_not_an_error(tmp_path: Path, repo_root: Path):
    """q0 run M03 20260921T215701Z re-sent `verified` for a verified task and
    was refused; nothing needs to happen, and nothing is journaled."""
    builder = _analyze_ready(tmp_path, repo_root, "CHG-967")
    advance_change(builder.change_dir, GATE)
    builder.step_decompose()
    record_red(builder.change_dir)  # `declared` needs the task's Red (audit 3, A-13)
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    receipts_before = len(flat_records(builder.change_dir))
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declared"]) == 0
    assert len(flat_records(builder.change_dir)) == receipts_before


def test_a_rejected_spec_returns_to_analyzed_with_a_receipt(tmp_path: Path, repo_root: Path):
    """Roadmap item 1: `decide --spec rejected` rewrote change.yaml to
    'analyzed' with no receipt; every other Core status write has one."""
    from deltafuse.core.decide import apply_decision
    from deltafuse.core.transitions import receipt_chain_errors

    builder = _analyze_ready(tmp_path, repo_root, "CHG-968")
    advance_change(builder.change_dir, GATE)
    (builder.change_dir / "spec-delta.md").write_text(
        "---\nchange: CHG-968\nstatus: proposed\nslices: [SLICE-01]\n"
        "added: []\nmodified: []\nremoved: []\n---\n\n# Spec\n",
        encoding="utf-8",
    )
    assert main(["state", str(builder.change_dir), "--change", "--status", "specification-proposed"]) == 0

    result = apply_decision(builder.change_dir, status="rejected", spec=True)
    assert result["change_status"] == "analyzed"
    assert _read_status(builder.change_dir) == "analyzed"
    receipt = flat_records(builder.change_dir)[-1]
    assert (receipt["kind"], receipt["from"], receipt["to"]) == ("decide", "specification-proposed", "analyzed")
    assert (receipt["verdict"], receipt["status"]) == ("spec", "rejected")
    assert receipt_chain_errors(tmp_path, builder.change_dir) == []
