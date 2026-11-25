"""The human sends a Change whose Verify recorded a gap back to Analyze (3.4 П5: `deltafuse return --to analyze`).

ref-m04-365-2 (2026-10-11) and Fuse-Back J03 (2026-10-09): Verify recorded `spec-gap` honestly -
Specify had left out a catalogue row, in a spec file no slice named - the `converged` gate refused
it, and no command led back: the queue chose Verify seven times and the run was stopped as stalled.
3.4 П5: the human returns the Change to any step before `converged`, with the reason; nothing is moved.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core.decide import DecideError, apply_decision, return_change
from deltafuse.core.installer import install
from deltafuse.core.gates import Ctx, fold
from deltafuse.core.protocol import done
from tests.fixtures.change_builder import MockChangeBuilder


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


def _gap_found(tmp_path: Path, repo_root: Path, outcome: str = "spec-gap") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-220", title="Gap")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    # 3.4 П5: Verify raises what it found as an issue (no verification.md is read)
    from tests.fixtures.change_builder import raise_issue

    data, code = raise_issue(builder.change_dir, f"{outcome}: the catalogue row is missing", task=None)
    assert code == 0, data
    return builder


def _halt_commands(product: Path) -> list[str]:
    from deltafuse.core.protocol import next_payload

    halt = next_payload(product)[0]["halt"] or {}
    return [c["command"] for c in halt.get("choices") or [] if c.get("command")]


def test_a_recorded_gap_halts_for_the_human_instead_of_verifying_again(tmp_path: Path, repo_root: Path):
    _gap_found(tmp_path, repo_root)
    queue = build_work_queue(tmp_path)
    assert not queue.ready
    reason = queue.blocked[0].reason
    assert "The Worker raised an issue on Verify: spec-gap" in reason
    assert any("deltafuse return docs/changes/CHG-220 --to analyze" in c for c in _halt_commands(tmp_path))


def test_every_gap_has_a_way_back(tmp_path: Path, repo_root: Path):
    """E4: `test-gap` had no Core route back; a return takes the Change to any step."""
    builder = _gap_found(tmp_path, repo_root, outcome="test-gap")
    assert any("--to analyze" in c for c in _halt_commands(tmp_path))
    return_change(builder.change_dir, to="implement", task="TASK-001", note="the test misses the boundary")
    assert fold(builder.change_dir).current == "implemented"
    assert Ctx(builder.change_dir).record("green", "TASK-001") is None  # taken before the return


def test_the_returned_change_walks_back_through_analyze_and_specify(tmp_path: Path, repo_root: Path):
    builder = _gap_found(tmp_path, repo_root)
    change = builder.change_dir

    result = return_change(change, to="analyze", note="audit.md lacks the row")
    assert result["ok"]
    # The return voids from `analyzed` - its gates, the Specify bits, the acceptance; no slice, task,
    # spec-delta or evidence file is rewritten or moved.
    state = fold(change)
    assert state.current == "analyzed" and state.last_gate == "intake"
    assert state.bit("specify", "system.core") is None and state.spec_verdict() is None
    assert not (change / "reopened").exists()
    assert (change / "evidence" / "green" / "TASK-001.yaml").is_file()
    ctx = Ctx(change)
    assert ctx.record("green", "TASK-001") is None  # a Green taken before the return does not count
    assert ctx.record("red", "TASK-001") is not None  # a Red counts until a return to Declare names it
    assert not state.chain_errors

    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "analyze" and ready[0].analyze_pass == "routing"
    assert "audit.md lacks the row" in ready[0].reason
    assert "docs/changes/*/slices/**" in ready[0].allowed_write
    from deltafuse.core.protocol import next_payload, render_text

    answer = next_payload(tmp_path)[0]
    # 3.4 П5: the same routing and slices as the human returned are refused (`analyzed.changed`).
    assert answer["requirement"]["id"] == "analyzed.changed" and answer["do"][-1] == f"deltafuse done {answer['path']}"
    assert "check-gate" not in render_text(answer) and "the same as the human returned" in answer["errors"][0]
    assert done(change)[1] == 1

    builder.rework("analyze")
    assert done(change)[1] == 0 and fold(change).last_gate == "analyzed"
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


def test_the_flags_that_reopened_are_gone(tmp_path: Path, repo_root: Path):
    """3.4 П5 (owner's decision 1): `--gap`, `--task ... reopened`, `--spec/--plan --status rejected` go."""
    builder = _gap_found(tmp_path, repo_root)
    with pytest.raises(TypeError):
        apply_decision(builder.change_dir, status="reopened", gap="spec-gap")  # type: ignore[call-arg]
    with pytest.raises(DecideError, match="deltafuse return"):
        apply_decision(builder.change_dir, status="reopened", task="TASK-001")
    with pytest.raises(DecideError, match="deltafuse return"):
        apply_decision(builder.change_dir, status="rejected", spec=True)
    with pytest.raises(DecideError, match="deltafuse return"):
        apply_decision(builder.change_dir, status="rejected", plan=True, note="no")


def test_tasks_missing_leaves_decompose_its_turn_for_a_slice_with_no_task(tmp_path: Path, repo_root: Path):
    """df-gates #5: after a return for tasks-missing, accepting the specification walked `decomposed` and
    `declaring` on the old tasks at once, so the task Decompose was to give the uncovered slice could never
    be declared and `next` never offered Decompose."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-221", title="Gap")
        .step_intake(claims=["CR-001", "CR-002"])
        .step_analyze(slices=["system.core", "system.extra"])
        .step_specify()
        .step_decompose()  # TASK-001 on system.core; system.extra gets no task
        .step_declare()
        .step_implement()
    )
    change = builder.change_dir
    return_change(change, to="analyze", note="system.extra needs a task")
    builder.rework("analyze")
    assert done(change)[1] == 0 and fold(change).last_gate == "analyzed"
    builder.specify_slices()
    accepted = apply_decision(change, status="accepted", spec=True)
    assert accepted["ok"], accepted

    assert fold(change).last_gate == "specified"
    ready = build_work_queue(tmp_path).ready
    assert ready and ready[0].step == "decompose" and "system.extra" in ready[0].reason, ready

    task = (change / "tasks" / "TASK-001.md").read_text(encoding="utf-8")
    (change / "tasks" / "TASK-002.md").write_text(
        task.replace("TASK-001", "TASK-002").replace("slice: system.core", "slice: system.extra")
        .replace("status: declared", "status: pending"),
        encoding="utf-8",
    )
    builder.vouch_written()  # as the Writer records it (3.4 П10)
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
