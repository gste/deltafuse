"""The human sends a Change whose Verify recorded `spec-gap` back to Analyze.

ref-m04-365-2 (2026-10-11) and Fuse-Back J03 (2026-10-09): Verify recorded `spec-gap` honestly -
Specify had left out a catalogue row, in a spec file no slice named - the `converged` gate refused
it, and no command led back: the queue chose Verify seven times and the run was stopped as stalled.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core.decide import DecideError, apply_decision
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.installer import install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import done
from tests.fixtures.change_builder import REGRESSION_TEST, MockChangeBuilder


def build_work_queue(root):
    """Each active Change's step as the leash reads it (protocol.Selection.item): the Worker's in
    `ready` (the one `next` picks first), the human's in `blocked` - the queue view 3.4 П9 removed."""
    from types import SimpleNamespace

    from deltafuse.core.protocol import pick, selections

    found = selections(root)
    first = pick(found)
    items = [s.item() for s in sorted(found, key=lambda s: (s is not first, s.ctx.change_id))]
    return SimpleNamespace(ready=[i for i in items if i.kind == "ready"],
                           blocked=[i for i in items if i.kind != "ready"])



def _status(path: Path) -> str:
    if path.name == "change.yaml":
        return str(yaml.safe_load(path.read_text(encoding="utf-8")).get("status"))
    meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
    return str(meta.get("status"))


def _gap_found(tmp_path: Path, repo_root: Path, outcome: str = "spec-gap") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-220", title="Gap")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    (builder.change_dir / "verification.md").write_text(
        f"# Verification\n\n- Outcome: {outcome}\n\nThe catalogue row is missing.\n", encoding="utf-8"
    )
    verification_run(builder)
    return builder


def verification_run(builder: MockChangeBuilder) -> None:
    """Verify ran the suite before it wrote its verdict: the gate table reads the run first (3.4 П9)."""
    (builder.change_dir / "evidence" / "verification").mkdir(parents=True, exist_ok=True)
    builder._write_evidence(builder.change_dir / "evidence" / "verification" / "run.yaml", {
        "schema_version": 4, "change": builder.change_id, "phase": "suite",
        "timestamp": "2026-09-05T12:20:00Z", "command": "pytest tests/", "exit_code": 0, "result": "passed",
        "summary": "Verification pass passed", "tests": {"source": "pytest", "passed": [REGRESSION_TEST]},
        "changed_paths": [], "spec_status": "unchanged", "base_revision": builder._baseline_revision(),
    })


def _halt_commands(product: Path) -> list[str]:
    from deltafuse.core.protocol import next_payload

    halt = next_payload(product)[0]["halt"] or {}
    return [c["command"] for c in halt.get("choices") or [] if c.get("command")]


def test_a_recorded_gap_halts_for_the_human_instead_of_verifying_again(tmp_path: Path, repo_root: Path):
    _gap_found(tmp_path, repo_root)
    queue = build_work_queue(tmp_path)
    assert not queue.ready
    reason = queue.blocked[0].reason
    assert "Verify recorded the gap 'spec-gap'" in reason
    assert any("--gap spec-gap --status reopened" in c for c in _halt_commands(tmp_path))


def test_a_gap_with_no_route_still_halts_and_says_so(tmp_path: Path, repo_root: Path):
    builder = _gap_found(tmp_path, repo_root, outcome="test-gap")
    assert "no route back for this gap" in build_work_queue(tmp_path).blocked[0].reason
    with pytest.raises(DecideError, match="no Core route back"):
        apply_decision(builder.change_dir, status="reopened", gap="test-gap")


def test_the_reopened_gap_walks_back_through_analyze_and_specify(tmp_path: Path, repo_root: Path):
    builder = _gap_found(tmp_path, repo_root)
    change = builder.change_dir

    result = apply_decision(change, status="reopened", gap="spec-gap", note="audit.md lacks the row")
    assert result["ok"]
    # 3.4 П9: the verdict voids from `analyzed` - its gates, the Specify bits, the acceptance; no
    # slice, task or spec-delta file is rewritten.
    state = fold(change)
    assert state.current == "analyzed" and state.last_gate == "intake"
    assert state.bit("specify", "SLICE-01") is None and state.spec_verdict() is None
    archive = change / "reopened" / "verify.1"
    assert (archive / "verification.md").is_file() and not (change / "verification.md").exists()
    assert (archive / "evidence" / "green" / "TASK-001.yaml").is_file()
    assert not (change / "evidence" / "green" / "TASK-001.yaml").exists()
    assert (change / "evidence" / "red" / "TASK-001.yaml").is_file()
    assert not state.chain_errors

    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "analyze" and ready[0].analyze_pass == "gap"
    assert "audit.md lacks the row" in ready[0].reason
    assert "docs/changes/*/slices/**" in ready[0].allowed_write
    # The gap pass closes with `deltafuse done` (3.4 П9), never check-gate.
    from deltafuse.core.protocol import next_payload, render_text

    answer = next_payload(tmp_path)[0]
    assert answer["requirement"]["id"] == "analyzed.gap" and answer["do"][-1] == f"deltafuse done {answer['path']}"
    assert "check-gate" not in render_text(answer)
    skill = (repo_root / "process" / "skills" / "analyze" / "SKILL.md").read_text(encoding="utf-8")
    assert "- `analyzed.gap`:" in skill and "deltafuse advance" not in skill and "deltafuse done" not in skill

    assert done(change)[1] == 0 and fold(change).last_gate == "analyzed"  # the gap pass's done
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "specify" and ready[0].specify_pass == "slice"

    builder.specify_slices()
    accepted = apply_decision(change, status="accepted", spec=True)
    assert accepted["ok"], accepted
    # The Worker says `done` in Decompose once (section 5): decomposed and declared hold on what is
    # on disk; implemented waits for a fresh Green.
    assert fold(change).last_gate == "specified"
    assert done(change)[1] == 0 and fold(change).last_gate == "declared"
    assert not fold(change).chain_errors
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "implement" and ready[0].task == "TASK-001"


def test_reopen_needs_the_recorded_gap(tmp_path: Path, repo_root: Path):
    builder = _gap_found(tmp_path, repo_root)
    (builder.change_dir / "verification.md").write_text("# V\n\n- Outcome: converged\n", encoding="utf-8")
    with pytest.raises(DecideError, match="records no gap"):
        apply_decision(builder.change_dir, status="reopened", gap="spec-gap")


def test_tasks_missing_goes_back_to_analyze_to_route_its_claims(tmp_path: Path, repo_root: Path):
    """2026-10-27, an owner's service: three claims routed to a slice that got no task, though the
    other slices' tasks tested them; Verify recorded tasks-missing and nothing led back."""
    builder = _gap_found(tmp_path, repo_root, outcome="tasks-missing")
    change = builder.change_dir
    assert build_work_queue(tmp_path).blocked
    assert any("--gap tasks-missing --status reopened" in c for c in _halt_commands(tmp_path))

    result = apply_decision(change, status="reopened", gap="tasks-missing", note="CR-008 is tested by TASK-001")
    assert result["ok"] and fold(change).current == "analyzed" and not fold(change).chain_errors
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "analyze" and ready[0].analyze_pass == "gap"
    assert "Route each claim the gap names" in ready[0].reason
    assert "docs/changes/*/routing.yaml" in ready[0].allowed_write


def test_tasks_missing_leaves_decompose_its_turn_for_a_slice_with_no_task(tmp_path: Path, repo_root: Path):
    """df-gates #5: after `decide --gap tasks-missing`, accepting the specification walked
    `decomposed` and `declaring` on the old tasks at once, so the task Decompose was to give the
    uncovered slice could never be declared and `next` never offered Decompose (CHANGELOG 3.3.12:
    the gap pass "leaves them for Decompose to give their slice a task")."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-221", title="Gap")
        .step_intake(claims=["CR-001", "CR-002"])
        .step_analyze(slices=["SLICE-01", "SLICE-02"])
        .step_specify()
        .step_decompose()  # TASK-001 on SLICE-01; SLICE-02 gets no task
        .step_declare()
        .step_implement()
    )
    change = builder.change_dir
    (change / "verification.md").write_text(
        "# Verification\n\n- Outcome: tasks-missing\n\nCR-002 (SLICE-02) has no task.\n", encoding="utf-8"
    )
    apply_decision(change, status="reopened", gap="tasks-missing", note="SLICE-02 needs a task")
    assert done(change)[1] == 0 and fold(change).last_gate == "analyzed"
    builder.specify_slices()
    accepted = apply_decision(change, status="accepted", spec=True)
    assert accepted["ok"], accepted

    assert fold(change).last_gate == "specified"
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "decompose" and "SLICE-02" in ready[0].reason, ready

    task = (change / "tasks" / "TASK-001.md").read_text(encoding="utf-8")
    (change / "tasks" / "TASK-002.md").write_text(
        task.replace("TASK-001", "TASK-002").replace("slice: SLICE-01", "slice: SLICE-02")
        .replace("status: declared", "status: pending"),
        encoding="utf-8",
    )
    assert done(change)[1] == 0 and fold(change).last_gate == "decomposed"
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "declare" and ready[0].task == "TASK-002", ready
    # Declare records the task's Red first: since audit 3 (A-13) `declared` needs it.
    builder._write_evidence(change / "evidence" / "red" / "TASK-002.yaml", {
        "schema_version": 4, "change": "CHG-221", "task": "TASK-002", "phase": "red",
        "timestamp": "2026-11-18T12:00:00Z", "command": "pytest tests/test_task-002.py", "exit_code": 1,
        "result": "expected-failure", "red": "authentic", "summary": "failed",
        "changed_paths": ["tests/test_task-002.py"], "spec_status": "unchanged",
        "tests": {"source": "pytest", "failed": ["tests.test_task_002::test_x"]},
    })
    assert done(change)[1] == 0 and fold(change).last_gate == "declared"
