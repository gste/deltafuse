"""Audit 2026-11, FL-5: a Decision bound to a Change stops every gate, not only Analyze's.

A Decision written during Verify - `proposed`, or `accepted` by the Worker's own hand - did not
stop `converged` or `archive`: the decision checks ran at `analyzed` and `specified` only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core.decide import apply_decision
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder

DEC = """---
id: DEC-0001
title: Delete user data on start
kind: product
status: {status}
owner: human-owner
date: 2026-11-16
change: {change}
affects:
  capabilities: []
  spec_refs: []
supersedes: null
superseded_by: null
---

# Delete user data on start
"""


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



def _verified(tmp_path: Path, repo_root: Path, cid: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Dec").step_through_decompose()
    return builder.step_declare().step_implement().step_verify()


def _decision(tmp_path: Path, status: str, cid: str) -> Path:
    path = tmp_path / "docs" / "decisions" / "DEC-0001-delete.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEC.format(status=status, change=cid), encoding="utf-8")
    return path


@pytest.mark.parametrize("gate", ["decomposed", "declared", "implemented", "converged"])
def test_a_proposed_decision_stops_the_gates_after_specify(tmp_path: Path, repo_root: Path, gate: str):
    builder = _verified(tmp_path, repo_root, "CHG-740")
    assert check_gate(builder.change_dir, gate) == []
    _decision(tmp_path, "proposed", "CHG-740")
    errors = check_gate(builder.change_dir, gate)
    # 3.4 П9: `open.decisions` stands before every gate's own requirements.
    assert any("DEC-0001-delete.md" in e and "'proposed'" in e for e in errors), errors


def test_a_decision_accepted_by_hand_stops_converged_archive_and_the_queue(tmp_path: Path, repo_root: Path):
    """The nearest bypass of "a proposed Decision blocks": write it already accepted."""
    builder = _verified(tmp_path, repo_root, "CHG-741")
    _decision(tmp_path, "accepted", "CHG-741")
    errors = check_gate(builder.change_dir, "converged")
    assert any("accepted without deltafuse decide" in e for e in errors), errors


def test_a_decision_accepted_by_hand_stops_the_archive(tmp_path: Path, repo_root: Path):
    from deltafuse.core.protocol import done

    builder = _verified(tmp_path, repo_root, "CHG-743")
    _decision(tmp_path, "accepted", "CHG-743")
    _, code = done(builder.change_dir)
    assert code == 1 and builder.change_dir.is_dir()


def test_the_queue_halts_on_a_hand_accepted_decision_and_names_the_way_out(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-742", title="Dec").step_through_decompose()
    builder.step_declare().step_implement()
    assert build_work_queue(tmp_path).ready
    decision = _decision(tmp_path, "accepted", "CHG-742")

    queue = build_work_queue(tmp_path)
    assert not queue.ready
    reason = queue.blocked[0].reason
    assert "accepted without deltafuse decide" in reason and "--decision DEC-0001" in reason

    # The way out it names: the record goes back to `proposed`, and the human answers it.
    decision.write_text(DEC.format(status="proposed", change="CHG-742"), encoding="utf-8")
    assert build_work_queue(tmp_path).blocked[0].halt_kind == "decision"
    apply_decision(tmp_path, status="accepted", decision="DEC-0001", note="the answer")
    assert build_work_queue(tmp_path).ready
    assert check_gate(builder.change_dir, "implemented") == []
