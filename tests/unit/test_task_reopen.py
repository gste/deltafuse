"""The human returns a task to Declare: its declared oracle was wrong, and Declare runs again.

ref-m01-352 (2026-10-08): the reference declared a Red test no code could pass (blocked until
t=10, still asserted blocked at t=100), found the contradiction in Implement and marked the task
blocked, as the skill says. The human's only answer was to cancel it, which dropped the task's
whole promise. 3.4 П5: `deltafuse return <change> --to declare --task <id> --note "<why>"` voids
`declared` (one record, no archive): the task's Red taken before it no longer counts, the task is
declared again, the gate recorded again. Leaving `blocked` stays the human's: the Worker cannot.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core.decide import DecideError, return_change
from deltafuse.core.evidence import EvidenceRunError, run_evidence
from deltafuse.core.installer import install
from deltafuse.core.gates import Ctx, fold
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder, record_green_attempt

WRONG_ORACLE = "def test_penalty():\n    assert 10 > 100  # still blocked at t=100\n"
FIXED_ORACLE = "def test_penalty():\n    assert 10 < 100 and False  # fails until implemented\n"


def _decomposed(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id="CHG-180", title="Wrong oracle").step_through_decompose()


def _red(tmp_path: Path, builder: MockChangeBuilder, oracle: str):
    test_file = tmp_path / "tests" / "test_task-001.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text(oracle, encoding="utf-8")
    return run_evidence(
        builder.change_dir,
        phase="red",
        task="TASK-001",
    )


def _blocked_in_implement(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    builder = _decomposed(tmp_path, repo_root)
    assert _red(tmp_path, builder, WRONG_ORACLE).payload["result"] == "expected-failure"
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]
    record_green_attempt(builder.change_dir, "TASK-001")
    data, code = done(builder.change_dir, blocked="t=100 contradicts a 10 s penalty")
    assert code == 0 and data["recorded"] == ["blocked TASK-001"], data
    return builder


def test_the_worker_cannot_leave_blocked(tmp_path: Path, repo_root: Path):
    builder = _blocked_in_implement(tmp_path, repo_root)
    # 3.4 П9: `done` writes nothing past the block - the human's `open.blocked` stands first.
    data, code = done(builder.change_dir)
    assert code == 1 and data["recorded"] == [] and data["requirement"]["id"] == "open.blocked"
    assert done(builder.change_dir, blocked="again")[1] == 1  # nor does a second `--blocked`
    assert builder.task_status() == "blocked"
    assert "is blocked" in next_payload(tmp_path)[0]["instruction"]
    from tests.unit.test_gap_reopen import _halt_commands

    commands = _halt_commands(tmp_path)
    assert any("--task TASK-001 --status cancelled" in c for c in commands)
    assert any("deltafuse return docs/changes/CHG-180 --to declare --task TASK-001" in c for c in commands)


def test_the_human_returns_the_task_and_it_is_declared_again(tmp_path: Path, repo_root: Path):
    builder = _blocked_in_implement(tmp_path, repo_root)
    change = builder.change_dir

    result = return_change(change, to="declare", task="TASK-001", note="t=100 contradicts a 10 s penalty")
    assert result["ok"] and result["status"] == "returned" and result["task"] == "TASK-001"
    assert builder.task_status() == "pending"  # computed: its Red was taken before the return
    # 3.4 П5: nothing is moved - the record says what no longer counts (evidence `after`).
    assert (change / "evidence" / "red" / "TASK-001.yaml").is_file() and not (change / "reopened").exists()
    act = fold(change).task_verdict("TASK-001")["act"]
    assert (act["decision"], act["to"], act["void_from"], act["note"]) == (
        "returned", "declare", "declared", "t=100 contradicts a 10 s penalty")
    assert act["was"].startswith("sha256:")

    answer = next_payload(tmp_path)[0]
    assert answer["step"] == "declare" and answer["requirement"]["unit"] == "TASK-001"
    assert "returned TASK-001 to Declare" in answer["instruction"]
    assert "t=100 contradicts a 10 s penalty" in answer["instruction"]

    # Declare again with the Change past Declare: a new Red freezes the fixed oracle, and counts.
    red = _red(tmp_path, builder, FIXED_ORACLE)
    assert red.payload["result"] == "expected-failure" and red.payload["after"]
    assert Ctx(change).record("red", "TASK-001") is not None
    # Until that gate is recorded again Declare is open for the returned task: its Red may be taken again.
    assert _red(tmp_path, builder, FIXED_ORACLE).payload["result"] == "expected-failure"
    assert done(change)[0]["recorded"] == ["gate declared"]
    # Once `declared` is recorded again, Red is not taken again.
    with pytest.raises(EvidenceRunError, match="Red is not taken again"):
        _red(tmp_path, builder, FIXED_ORACLE)


def test_only_a_returned_task_is_declared_after_declare(tmp_path: Path, repo_root: Path):
    """Past a recorded `declared` gate no Red is taken - only a return (which voids it) opens Declare."""
    builder = _decomposed(tmp_path, repo_root)
    builder._core_advance("declared")
    with pytest.raises(EvidenceRunError, match="Red is not taken again"):
        _red(tmp_path, builder, WRONG_ORACLE)


def test_a_return_needs_a_reason_a_step_reached_and_a_step_that_takes_a_task(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    with pytest.raises(DecideError, match="needs the reason"):
        return_change(builder.change_dir, to="decompose", note=" ")
    with pytest.raises(DecideError, match="has not reached implement"):
        return_change(builder.change_dir, to="implement", note="why")
    with pytest.raises(DecideError, match="--task goes with --to declare or --to implement"):
        return_change(builder.change_dir, to="specify", task="TASK-001", note="why")
    with pytest.raises(DecideError, match="cancelling a task needs the reason"):
        from deltafuse.core.decide import apply_decision

        apply_decision(builder.change_dir, status="cancelled", task="TASK-001")
    assert builder.task_status() == "pending"
    assert fold(builder.change_dir).last_gate == "decomposed"  # nothing was recorded


def test_returning_restores_the_tasks_product_files_as_declaring_found_them(tmp_path: Path, repo_root: Path):
    """ref-m04-363-2 (2026-10-11): the code written in the blocked Implement stayed, the corrected
    oracle passed on it - Red already-green for a task promising a delta - and the run ended."""
    from deltafuse.core.task_snapshot import declaring_snapshot

    builder = _decomposed(tmp_path, repo_root)
    product = tmp_path / "src" / "core.py"
    product.parent.mkdir(parents=True, exist_ok=True)
    product.write_text("VALUE = 0\n", encoding="utf-8")
    assert _red(tmp_path, builder, WRONG_ORACLE).payload["result"] == "expected-failure"
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]
    from deltafuse.core.receipts import content_digest

    assert declaring_snapshot(builder.change_dir) == {"src/core.py": content_digest(product.read_bytes())}

    product.write_text("VALUE = 42  # Implement's attempt\n", encoding="utf-8")
    result = return_change(builder.change_dir, to="declare", task="TASK-001", note="wrong oracle")
    assert product.read_text(encoding="utf-8") == "VALUE = 0\n"
    assert "src/core.py" in result["written"]
    record = fold(builder.change_dir).task_verdict("TASK-001")
    assert record["paths"] == {"src/core.py": content_digest(b"VALUE = 0\n")}  # the leash vouches for it
    assert "back as the declared gate found them (src/core.py)" in next_payload(tmp_path)[0]["instruction"]


def test_an_altered_copy_refuses_the_return(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "core.py").write_text("VALUE = 0\n", encoding="utf-8")
    _red(tmp_path, builder, WRONG_ORACLE)
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]
    from deltafuse.core.receipts import content_digest
    from deltafuse.core.task_snapshot import snapshot_copy

    copy = snapshot_copy(builder.change_dir, content_digest((tmp_path / "src" / "core.py").read_bytes()))
    assert copy.is_file()
    copy.write_text("VALUE = 99\n", encoding="utf-8")
    with pytest.raises(DecideError, match="missing or altered"):
        return_change(builder.change_dir, to="declare", task="TASK-001", note="wrong")
    assert fold(builder.change_dir).last_gate == "declared"


def test_red_may_not_change_a_test_another_tasks_red_froze(tmp_path: Path, repo_root: Path):
    """ref-m02-366-1 (2026-10-11): TASK-003, declared again after a reopen, rewrote a test TASK-002's
    Red had frozen; two Reds froze two bodies of one test and the run went round Implement."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-181", title="Shared test file")
        .step_intake().step_analyze().step_specify()
        .step_decompose(tasks=[{"id": "TASK-001", "slice": "system.core", "depends_on": []},
                               {"id": "TASK-002", "slice": "system.core", "depends_on": []}])
    )
    shared = tmp_path / "tests" / "test_shared.py"
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_text("def test_first():\n    assert 1 == 2\n", encoding="utf-8")
    run_evidence(builder.change_dir, phase="red", task="TASK-001")

    shared.write_text(
        "def test_first():\n    assert 1 == 3  # rewritten\n\n\ndef test_second():\n    assert 2 == 3\n",
        encoding="utf-8",
    )
    with pytest.raises(EvidenceRunError, match="TASK-001's Red froze its oracle") as exc_info:
        run_evidence(builder.change_dir, phase="red", task="TASK-002")
    assert "test_first changed" in str(exc_info.value)
    assert not (builder.change_dir / "evidence" / "red" / "TASK-002.yaml").exists()

    # a new test beside the frozen one is fine
    shared.write_text("def test_first():\n    assert 1 == 2\n\n\ndef test_second():\n    assert 2 == 3\n", encoding="utf-8")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-002").payload["result"] == "expected-failure"


def test_a_snapshot_copy_is_named_by_content_so_a_deep_path_stays_short(tmp_path: Path, repo_root: Path):
    """Fuse-Back, Gradle J01 (2026-10-21): the copy mirrored the tree under
    `.deltafuse/snapshots/<change>/`, ~45 characters on top of a 104-character test path, and
    `git add` on Windows failed with "Filename too long". The copy is named by its sha256, and since
    3.4 (П1) it lies in the Change, which takes it to the archive."""
    from deltafuse.core.task_snapshot import record_declaring_snapshot, snapshot_copy

    deep = "src/main/java/fuseback/characterization/traffic_management/rate_limiting/TokenBucketLimiter.java"
    (tmp_path / deep).parent.mkdir(parents=True)
    (tmp_path / deep).write_text("class TokenBucketLimiter {}\n", encoding="utf-8")
    change = tmp_path / "docs" / "changes" / "CHG-001-negative-amount"
    (change / "tasks").mkdir(parents=True)
    (change / "tasks" / "TASK-001.md").write_text(
        f"---\nid: TASK-001\nallowed_paths: [{deep}]\n---\n", encoding="utf-8"
    )
    written = record_declaring_snapshot(tmp_path, change)
    [(rel, digest)] = written.items()
    copy = snapshot_copy(change, digest)
    assert rel == copy.relative_to(tmp_path).as_posix()
    assert copy.read_bytes() == (tmp_path / deep).read_bytes()
    assert len(copy.relative_to(change).as_posix()) == len("snapshots/") + 64
    assert not (tmp_path / ".deltafuse" / "snapshots").exists()
