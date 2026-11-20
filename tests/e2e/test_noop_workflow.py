"""E2E deterministic test: No-op / Bug Not-Reproduced / Unchanged Spec path."""

from pathlib import Path
import yaml
from deltafuse.core.fsm import check_gate, validate_change_package
from deltafuse.core.evidence import write_stamped_evidence
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder


def test_noop_not_reproduced_lifecycle(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-101", title="No-op Bug Investigation")

    builder.step_intake(["CR-001"])
    assert check_gate(builder.change_dir, "intake") == []

    builder.step_analyze(slices=["system.core"])
    assert check_gate(builder.change_dir, "analyzed") == []

    # Specify step indicates spec is unchanged
    builder.step_specify()
    assert check_gate(builder.change_dir, "specified") == []

    # Decompose into an investigation task
    builder.step_decompose([{
        "id": "TASK-001",
        "slice": "system.core",
        "depends_on": [],
    }])
    assert check_gate(builder.change_dir, "decomposed") == []

    # Declare evidence: not-reproduced
    red_dir = builder.change_dir / "evidence" / "red"
    red_dir.mkdir(parents=True, exist_ok=True)
    ev_not_rep = {
        "schema_version": 4,
        "change": "CHG-101",
        "task": "TASK-001",
        "phase": "red",
        "timestamp": "2026-09-05T12:00:00Z",
        "command": "pytest tests/test_bug.py",
        "exit_code": 0,
        "result": "not-reproduced",
        "summary": "Bug could not be reproduced under specified test conditions",
        "changed_paths": ["tests/test_bug.py"],
        "spec_status": "unchanged",
    }
    write_stamped_evidence(red_dir / "TASK-001.yaml", ev_not_rep, tmp_path)
    # The Red record declares the task (3.4 П9).
    assert check_gate(builder.change_dir, "declared") == []

    # The human closes the Change as not-reproduced (df-gates #6: a hand-set terminal status
    # no longer archives); the Red record above is the proof the Core asks for.
    from deltafuse.core.decide import apply_decision

    closed = apply_decision(
        builder.change_dir, status="not-reproduced", close=True, note="Bug could not be reproduced"
    )
    assert closed["ok"] and closed["change_status"] == "not-reproduced"

    # 3.4 П9 (decision 1): the close archives the package; it is valid there.
    assert not builder.change_dir.exists()
    [dest] = (tmp_path / "docs" / "archive" / "changes").glob(f"*-{builder.change_id}")
    assert validate_change_package(dest) == []


def test_not_reproduced_is_the_humans_from_analyze_declare_and_verify():
    """`not-reproduced` closes a Change from Analyze, Declare/Implement and Verify (with their proofs),
    not before Intake and not between Analyze and Decompose (3.4 П9: read from the records)."""
    from deltafuse.core.decide import _close_allowed
    from deltafuse.core.gates import fold_rows

    def at(*held: str):
        return fold_rows([{"kind": "gate", "act": {"gate": g}} for g in held], "CHG-101")

    assert _close_allowed("not-reproduced", at("intake")) is None  # Analyze
    assert _close_allowed("not-reproduced", at("intake", "analyzed", "specified", "decomposed")) is None  # Declare
    assert _close_allowed("not-reproduced", at("intake", "analyzed", "specified", "decomposed", "declared",
                                               "implemented")) is None  # Verify
    assert _close_allowed("not-reproduced", at()) is not None  # Intake still open
    assert _close_allowed("not-reproduced", at("intake", "analyzed")) is not None
