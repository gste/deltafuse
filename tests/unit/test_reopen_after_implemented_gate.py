"""Audit 2026-11, FL-8: a task blocked after the `implemented` gate and reopened can be declared.

With the Change at `implemented`, the human reopened a blocked task. `next` said "declare", and
`deltafuse state --task --status declared` refused: a task is declared again only while its
Change is `declared` or `implementing`. Only cancelling the task led out. 3.4 П9: the reopen voids
`declared` and every later gate; the task is declared again by its new Red.
"""

from __future__ import annotations

from pathlib import Path

from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.gates import Ctx, fold
from deltafuse.core.installer import install
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder, record, record_red


def _block(change: Path, cid: str) -> None:
    """The Worker's `done --blocked` for TASK-001 (its record; the Green-attempt rule has its own tests)."""
    record(change, cid, "issue", {"step": "implement", "task": "TASK-001", "note": "the oracle is wrong", "digest": "sha256:x"}, by="worker")


def _blocked_after_the_gate(tmp_path: Path, repo_root: Path, cid: str) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Late").step_through_decompose()
    builder.step_declare().step_implement()
    change = builder.change_dir
    assert fold(change).last_gate == "implemented"
    _block(change, cid)
    return change


def _next(tmp_path: Path) -> dict:
    return next_payload(tmp_path)[0]


def test_reopening_after_the_implemented_gate_returns_the_change_to_declared(tmp_path: Path, repo_root: Path):
    change = _blocked_after_the_gate(tmp_path, repo_root, "CHG-800")

    result = return_change(change, to="declare", task="TASK-001", note="the oracle was wrong")
    assert result["ok"]
    # The verdict voids from `declared`: the Change is back at Declare by its records, and the task is
    # pending again (its Red was taken before the return).
    state = fold(change)
    assert state.current == "declared" and state.last_gate == "decomposed" and state.issue is None
    assert Ctx(change).task_state("TASK-001") == "pending"

    data = _next(tmp_path)
    assert (data["step"], data["requirement"]["unit"]) == ("declare", "TASK-001")
    # The step `next` names can be carried out: Red again - on another oracle than the human returned (3.4 П5,
    # `declared.changed`) - then `done` records `declared` again.
    record_red(change, freeze=True)
    again = _next(tmp_path)
    assert (again["step"], again["gate"], again["requirement"]) == ("declare", "declared", None)
    _, code = done(change)
    assert code == 0 and fold(change).last_gate == "declared"  # Implement next, on the fixed oracle
    assert _next(tmp_path)["step"] == "implement"


def test_the_gate_already_passed_is_not_resumed_but_asked_again(tmp_path: Path, repo_root: Path):
    """The nearest bypass: the voided gates are not put back - `done` asks every requirement again."""
    change = _blocked_after_the_gate(tmp_path, repo_root, "CHG-801")
    return_change(change, to="declare", task="TASK-001", note="the oracle is wrong")
    data, code = done(change)
    assert data["recorded"] == [] and data["requirement"]["id"] == "declared.red"
    assert fold(change).held.get("implemented") is None and fold(change).held.get("converged") is None


def test_reopening_before_the_gate_leaves_the_change_where_it_is(tmp_path: Path, repo_root: Path):
    """The twin path: the Change is still in Implement."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-802", title="Early").step_through_decompose().step_declare()
    change = builder.change_dir
    builder._core_advance("declared")
    _block(change, "CHG-802")
    result = return_change(change, to="declare", task="TASK-001", note="the oracle is wrong")
    # Every reopen voids `declared` (3.5); the Change is in Declare again by its records.
    assert result["ok"] and fold(change).current == "declared" and not fold(change).chain_errors
