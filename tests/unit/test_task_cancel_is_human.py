"""Cancelling a task is the human's decision, not the Worker's.

ref-m02-338 observation (2026-10-04): `deltafuse state --status cancelled` let the Worker
drop a pending task with no condition; only the bench's hidden suite would have noticed a
hard task quietly cancelled. 3.4 П9: the Worker has no command that cancels - it reports a task
it cannot do with `done --blocked`; the human cancels with
`deltafuse decide <change-dir> --task <id> --status cancelled`, and only that verdict cancels.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core import gate_password
from deltafuse.core.transitions import task_verdict
from deltafuse.core.decide import DecideError, apply_decision
from deltafuse.core.installer import install
from deltafuse.core.protocol import done, selections
from tests.fixtures.change_builder import MockChangeBuilder, raise_issue, record_green_attempt


def _decomposed(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id="CHG-160", title="Hard task").step_through_decompose()


def _halted_on(root: Path, task: str) -> bool:
    return any(s.owner == "human" and s.unit == task for s in selections(root))


def test_the_worker_cannot_cancel_a_task(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    # A cancel written into the task file by hand is not a verdict: the task stays live.
    task = builder.change_dir / "tasks" / "TASK-001.md"
    text = task.read_text(encoding="utf-8")
    meta = yaml.safe_load(text.split("---")[1])
    meta["status"] = "cancelled"
    task.write_text("---\n" + yaml.safe_dump(meta, sort_keys=False) + "---" + text.split("---", 2)[2], encoding="utf-8")
    assert builder.task_status() == "pending"


def test_the_human_cancels_a_blocked_task_and_the_receipt_says_so(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    record_green_attempt(builder.change_dir, "TASK-001")
    builder._core_advance("declared")
    data, code = raise_issue(builder.change_dir, "the oracle cannot pass")
    assert code == 0 and data["recorded"] == ["issue TASK-001"]
    assert _halted_on(tmp_path, "TASK-001")

    result = apply_decision(builder.change_dir, status="cancelled", task="TASK-001", note="not needed")
    assert result["ok"] and result["gate"] == "task" and result["from"] == "declared"
    assert builder.task_status() == "cancelled"
    assert task_verdict(builder.change_dir, "TASK-001") == "cancelled"
    assert not _halted_on(tmp_path, "TASK-001")


def test_decide_task_takes_only_cancelled_and_honours_the_password(tmp_path: Path, repo_root: Path, monkeypatch):
    builder = _decomposed(tmp_path, repo_root)
    with pytest.raises(DecideError, match="only --status cancelled"):
        apply_decision(builder.change_dir, status="accepted", task="TASK-001")

    monkeypatch.setattr(gate_password, "is_enabled", lambda root: True)
    with pytest.raises(DecideError, match="password"):
        apply_decision(builder.change_dir, status="cancelled", task="TASK-001", note="not needed")
    assert builder.task_status() == "pending"
