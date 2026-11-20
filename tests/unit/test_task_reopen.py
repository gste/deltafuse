"""The human reopens a blocked task: its declared oracle was wrong, and Declare runs again.

ref-m01-352 (2026-10-08): the reference declared a Red test no code could pass (blocked until
t=10, still asserted blocked at t=100), found the contradiction in Implement and marked the task
blocked, as the skill says. The human's only answer was to cancel it, which dropped the task's
whole promise. `deltafuse decide <change> --task <id> --status reopened` archives the task's
evidence and voids `declared` (3.4 П9): the task is declared again, the gate recorded again.
Leaving `blocked` stays the human's: the Worker cannot.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from deltafuse.core.decide import DecideError, apply_decision
from deltafuse.core.evidence import EvidenceRunError, run_evidence
from deltafuse.core.installer import install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import done, next_payload
from deltafuse.core.transitions import task_reopened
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
        argv=[sys.executable, "-m", "pytest", "tests/test_task-001.py"],
        changed_paths=["tests/test_task-001.py"],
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
    assert any("--task TASK-001 --status reopened" in c for c in commands)


def test_the_human_reopens_and_the_task_is_declared_again(tmp_path: Path, repo_root: Path):
    builder = _blocked_in_implement(tmp_path, repo_root)
    change = builder.change_dir

    result = apply_decision(change, status="reopened", task="TASK-001", note="t=100 contradicts a 10 s penalty")
    assert result["ok"] and result["status"] == "reopened" and result["from"] == "blocked"
    assert builder.task_status() == "pending"  # computed: no Red, no standing block
    assert not (change / "evidence" / "red" / "TASK-001.yaml").exists()
    archive = change / "reopened" / "TASK-001.1"
    assert (archive / "red.yaml").is_file()
    info = yaml.safe_load((archive / "reopen.yaml").read_text(encoding="utf-8"))
    # The failed Green the block rests on goes with the Red it answered.
    assert info["archived"] == ["red.yaml", "green.yaml"] and info["note"] == "t=100 contradicts a 10 s penalty"
    assert task_reopened(builder.change_dir, "TASK-001")

    answer = next_payload(tmp_path)[0]
    assert answer["step"] == "declare" and answer["requirement"]["unit"] == "TASK-001"
    assert "human reopened it" in answer["instruction"] and "reopened/TASK-001.1/" in answer["instruction"]
    assert "t=100 contradicts a 10 s penalty" in answer["instruction"]

    # Declare again with the Change past Declare: a new Red freezes the fixed oracle.
    assert _red(tmp_path, builder, FIXED_ORACLE).payload["result"] == "expected-failure"
    answer = next_payload(tmp_path)[0]
    # The reopen voided `declared` (3.4 П9): with the Red back, that gate holds and is recorded again.
    assert answer["step"] == "declare" and answer["requirement"] is None and "holds" in answer["instruction"]
    # Until that gate is recorded again Declare is open for the reopened task: its Red may be taken
    # again (3.4 П9 - red_taken_errors reads the records); once `declared` stands it may not.
    assert _red(tmp_path, builder, FIXED_ORACLE).payload["result"] == "expected-failure"
    # The archive sits outside evidence/: no gate reads it as a live record.
    from deltafuse.core.fsm import check_gate

    gate_errors = check_gate(change, "implemented")
    assert gate_errors and not any("reopened" in e for e in gate_errors), gate_errors

    # Once `declared` is recorded again, Red is not taken again.
    assert done(change)[0]["recorded"] == ["gate declared"]
    with pytest.raises(EvidenceRunError, match="Red is not taken again"):
        _red(tmp_path, builder, FIXED_ORACLE)
    # A second block and reopen archives under the next number.
    record_green_attempt(change, "TASK-001")
    assert done(change, blocked="still wrong")[0]["recorded"] == ["blocked TASK-001"]
    apply_decision(change, status="reopened", task="TASK-001")
    assert (change / "reopened" / "TASK-001.2" / "red.yaml").is_file()


def test_only_a_reopened_task_is_declared_after_declare(tmp_path: Path, repo_root: Path):
    """Past a recorded `declared` gate no Red is taken - only a reopen (which voids it) opens Declare."""
    builder = _decomposed(tmp_path, repo_root)
    builder._core_advance("declared")
    with pytest.raises(EvidenceRunError, match="Red is not taken again"):
        _red(tmp_path, builder, WRONG_ORACLE)


def test_reopen_needs_a_blocked_task_and_a_note_needs_reopen(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    with pytest.raises(DecideError, match="only a blocked task is reopened"):
        apply_decision(builder.change_dir, status="reopened", task="TASK-001")
    with pytest.raises(DecideError, match="--note goes only with --status reopened"):
        apply_decision(builder.change_dir, status="cancelled", task="TASK-001", note="why")
    assert builder.task_status() == "pending"
    assert fold(builder.change_dir).last_gate == "decomposed"  # nothing was recorded


def test_the_leash_takes_the_archive_as_the_humans_write(tmp_path: Path, repo_root: Path):
    from deltafuse.core.leash import vouched_digests, vouched_path

    def vouched(rel):
        return vouched_path(tmp_path, rel, head=None, vouched=vouched_digests(tmp_path))

    builder = _blocked_in_implement(tmp_path, repo_root)
    archive = "docs/changes/CHG-180/reopened/TASK-001.1/reopen.yaml"
    apply_decision(builder.change_dir, status="reopened", task="TASK-001")
    assert vouched(archive) and vouched("docs/changes/CHG-180/reopened/TASK-001.1/red.yaml")
    assert vouched("docs/changes/CHG-180/evidence/red/TASK-001.yaml")  # moved away: `deleted`
    notes = tmp_path / "docs/changes/CHG-180/reopened/TASK-001.1/notes.md"
    notes.write_text("by hand", encoding="utf-8")
    assert not vouched("docs/changes/CHG-180/reopened/TASK-001.1/notes.md")
    from deltafuse.core.leash import reopened_red_path

    assert reopened_red_path(tmp_path, "docs/changes/CHG-180/evidence/red/TASK-001.yaml")
    assert not reopened_red_path(tmp_path, "docs/changes/CHG-180/evidence/red/TASK-002.yaml")
    assert not reopened_red_path(tmp_path, "docs/changes/CHG-180/evidence/green/TASK-001.yaml")


def test_reopening_restores_the_tasks_product_files_as_declaring_found_them(tmp_path: Path, repo_root: Path):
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
    record_green_attempt(builder.change_dir, "TASK-001")
    assert done(builder.change_dir, blocked="wrong")[1] == 0
    result = apply_decision(builder.change_dir, status="reopened", task="TASK-001")
    assert product.read_text(encoding="utf-8") == "VALUE = 0\n"
    assert "src/core.py" in result["written"]
    info = yaml.safe_load((builder.change_dir / "reopened" / "TASK-001.1" / "reopen.yaml").read_text(encoding="utf-8"))
    assert info["restored"] == ["src/core.py"]
    assert "back as the declared gate found them (src/core.py)" in next_payload(tmp_path)[0]["instruction"]


def test_an_altered_copy_refuses_the_reopen(tmp_path: Path, repo_root: Path):
    import hashlib

    from deltafuse.core.task_snapshot import snapshot_copy

    builder = _decomposed(tmp_path, repo_root)
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "core.py").write_text("VALUE = 0\n", encoding="utf-8")
    _red(tmp_path, builder, WRONG_ORACLE)
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]
    from deltafuse.core.receipts import content_digest

    copy = snapshot_copy(builder.change_dir, content_digest((tmp_path / "src" / "core.py").read_bytes()))
    assert copy.is_file()
    copy.write_text("VALUE = 99\n", encoding="utf-8")
    record_green_attempt(builder.change_dir, "TASK-001")
    assert done(builder.change_dir, blocked="wrong")[1] == 0
    with pytest.raises(DecideError, match="missing or altered"):
        apply_decision(builder.change_dir, status="reopened", task="TASK-001")
    assert builder.task_status() == "blocked"


def test_red_may_not_change_a_test_another_tasks_red_froze(tmp_path: Path, repo_root: Path):
    """ref-m02-366-1 (2026-10-11): TASK-003, declared again after a reopen, rewrote a test TASK-002's
    Red had frozen; two Reds froze two bodies of one test and the run went round Implement."""
    from deltafuse.core.evidence import EvidenceRunError

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-181", title="Shared test file")
        .step_intake().step_analyze().step_specify()
        .step_decompose(tasks=[{"id": "TASK-001", "slice": "SLICE-01", "depends_on": []},
                               {"id": "TASK-002", "slice": "SLICE-01", "depends_on": []}])
    )
    shared = tmp_path / "tests" / "test_shared.py"
    shared.parent.mkdir(parents=True, exist_ok=True)
    shared.write_text("def test_first():\n    assert 1 == 2\n", encoding="utf-8")
    run_evidence(builder.change_dir, phase="red", task="TASK-001",
                 argv=[sys.executable, "-m", "pytest", "tests/test_shared.py"],
                 changed_paths=["tests/test_shared.py"])

    shared.write_text(
        "def test_first():\n    assert 1 == 3  # rewritten\n\n\ndef test_second():\n    assert 2 == 3\n",
        encoding="utf-8",
    )
    with pytest.raises(EvidenceRunError, match="TASK-001's Red froze its oracle") as exc_info:
        run_evidence(builder.change_dir, phase="red", task="TASK-002",
                     argv=[sys.executable, "-m", "pytest", "tests/test_shared.py"],
                 changed_paths=["tests/test_shared.py"])
    assert "test_first changed" in str(exc_info.value)
    assert not (builder.change_dir / "evidence" / "red" / "TASK-002.yaml").exists()

    # a new test beside the frozen one is fine
    shared.write_text("def test_first():\n    assert 1 == 2\n\n\ndef test_second():\n    assert 2 == 3\n", encoding="utf-8")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-002",
                        argv=[sys.executable, "-m", "pytest", "tests/test_shared.py::test_second"],
                        changed_paths=["tests/test_shared.py"]).payload["result"] == "expected-failure"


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


def test_a_reopen_counts_only_for_the_task_of_its_own_change(tmp_path: Path, repo_root: Path):
    """Codebase audit 2026-10-21: the leash looked the reopen up by task id alone, so reopening
    TASK-001 of one Change let a Red record or an archive of TASK-001 in another Change through."""
    from deltafuse.core.leash import reopened_red_path

    builder = _blocked_in_implement(tmp_path, repo_root)
    apply_decision(builder.change_dir, status="reopened", task="TASK-001", note="wrong oracle")
    other = tmp_path / "docs" / "changes" / "CHG-181"
    other.mkdir(parents=True)
    (other / "change.yaml").write_text("id: CHG-181\n", encoding="utf-8")

    assert reopened_red_path(tmp_path, "docs/changes/CHG-180/evidence/red/TASK-001.yaml")
    assert not reopened_red_path(tmp_path, "docs/changes/CHG-181/evidence/red/TASK-001.yaml")

