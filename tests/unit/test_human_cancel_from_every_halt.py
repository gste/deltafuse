"""Audit 2026-11, FL-16: the command a halt names has to work from the state that halts.

The already-green halt tells the human to cancel the task with `deltafuse decide <change>
--task <id> --status cancelled`. For a task in `declaring` - where a Worker that marked the
step started leaves it - the command exited 1: the task table had no `declaring -> cancelled`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core.decide import apply_decision
from deltafuse.core.evidence import write_stamped_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.protocol import next_payload
from tests.fixtures.change_builder import MockChangeBuilder


def _already_green(builder: MockChangeBuilder, task_id: str = "TASK-001") -> None:
    write_stamped_evidence(
        builder.change_dir / "evidence" / "red" / f"{task_id}.yaml",
        {
            "schema_version": 4, "change": builder.change_id, "task": task_id, "phase": "red",
            "timestamp": "2026-11-17T10:00:00Z", "command": "pytest tests/test_task-001.py", "exit_code": 0,
            "result": "already-green", "summary": "passes", "changed_paths": ["tests/test_task-001.py"],
            "spec_status": "unchanged",
        },
        builder.root_dir,
    )


def test_the_already_green_halt_names_a_cancel_that_works(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-790", title="Green").step_through_decompose()
    change = builder.change_dir
    _already_green(builder)  # 3.4 П9: the Red is what the task is; no status is set

    data, _ = next_payload(tmp_path)
    assert data["requirement"]["id"] == "declared.contradiction" and data["halt"]["kind"] == "blocked"
    commands = [row["command"] or "" for row in data["halt"]["choices"]]
    assert any("--task TASK-001 --status cancelled" in c for c in commands)

    result = apply_decision(change, status="cancelled", task="TASK-001", note="not needed")
    # `from` is the task's computed state: its Red stands.
    assert result["ok"] and result["from"] == "declared"
    from deltafuse.core.gates import Ctx

    assert Ctx(change).task_state("TASK-001") == "cancelled"
    assert not any("TASK-001 is 'cancelled'" in e for e in check_gate(change, "declared"))


def test_the_human_cancels_a_task_in_Implement(tmp_path: Path, repo_root: Path):
    """The twin: a task the Worker left in Implement (past the `declared` gate)."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-791", title="Impl").step_through_decompose().step_declare()
    change = builder.change_dir
    builder._core_advance("declared")
    # The task is `declared` by its Red (no status is read); the human cancels it all the same.
    assert apply_decision(change, status="cancelled", task="TASK-001", note="not needed")["from"] == "declared"


def test_the_worker_has_no_command_that_cancels(tmp_path: Path, repo_root: Path):
    """3.4 П9: only `decide` cancels; `done` takes no task and no status, and `state` is gone."""
    from deltafuse.cli import main

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-792", title="No").step_through_decompose()
    with pytest.raises(SystemExit):
        main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "cancelled"])
    with pytest.raises(SystemExit):
        main(["done", str(builder.change_dir), "--task", "TASK-001"])
    from deltafuse.core.gates import Ctx

    assert Ctx(builder.change_dir).task_state("TASK-001") == "pending"
