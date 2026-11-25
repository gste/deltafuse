"""A task's Red is about that task's tests - not about every test written in Declare.

Audit 2026-11-17 (FE-1): Declare runs for every task before Implement, so TASK-001's Red test is
still failing when TASK-002 takes its Red. Read as TASK-002's, it made that Red authentic while the
task's own test already passed, and `implemented` closed with no delta. A test another task's Red
recorded as failing is that task's test. Since 3.4 П3 the Core runs every test file written since
`decomposed` (the task's own, when its allowed_paths name them) and leaves the siblings' out by id.
"""

from __future__ import annotations

from pathlib import Path

from deltafuse.core.evidence import run_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.gates import Ctx
from tests.fixtures.evidence_kit import git_init, only, product, write

HEAD = "import sys\nsys.path.insert(0, 'src')\nimport limiter\n\n\n"
COOLDOWN = "def test_cooldown():\n    assert limiter.cooldown() >= 30\n"
BURST = "def test_burst():\n    assert limiter.burst() == 5\n"
SHARED = ["src/limiter.py", "tests/test_cooldown.py", "tests/test_burst.py", "tests/test_shared.py"]


def _two_tasks(tmp_path: Path, repo_root: Path, *, own: bool = False):
    tasks = (
        ({"id": "TASK-001", "allowed_paths": ["src/limiter.py", "tests/test_cooldown.py"]},
         {"id": "TASK-002", "allowed_paths": ["src/limiter.py", "tests/test_burst.py"]})
        if own else ("TASK-001", "TASK-002")
    )
    write(tmp_path / "src/limiter.py", "def cooldown():\n    return 0\n\n\ndef burst():\n    return 5\n")
    builder = product(tmp_path, repo_root, tasks=tasks, allowed=SHARED)
    (tmp_path / "tests").mkdir(exist_ok=True)
    git_init(tmp_path)
    return builder


def _red(builder, task: str):
    return run_evidence(builder.change_dir, phase="red", task=task)


def test_a_siblings_failing_test_is_not_this_tasks_red(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    write(tmp_path / "tests/test_cooldown.py", HEAD + COOLDOWN)
    red1 = _red(builder, "TASK-001")
    assert red1.authentic, red1.errors

    write(tmp_path / "tests/test_burst.py", HEAD + BURST)  # the behaviour is already there
    red2 = _red(builder, "TASK-002")
    assert not red2.authentic
    assert red2.payload["tests"]["failed"] == []
    assert "red_oracle_tests" not in red2.payload
    assert only(red2.errors, "TASK-001's Red"), red2.errors
    # ... and so the chain that closed `implemented` with no delta stops at Declare.
    assert Ctx(builder.change_dir).task_state("TASK-002") == "pending"
    assert any("TASK-001's Red" in e for e in check_gate(builder.change_dir, "declared"))


def test_a_siblings_test_in_the_same_file_is_not_this_tasks_red(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    write(tmp_path / "tests/test_shared.py", HEAD + COOLDOWN)
    assert _red(builder, "TASK-001").authentic
    write(tmp_path / "tests/test_shared.py", HEAD + COOLDOWN + "\n\n" + BURST)
    red2 = _red(builder, "TASK-002")
    assert not red2.authentic and red2.payload["red"] == "absent"


def test_the_tasks_own_failing_test_is_red_beside_a_siblings(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    write(tmp_path / "tests/test_cooldown.py", HEAD + COOLDOWN)
    assert _red(builder, "TASK-001").authentic
    write(tmp_path / "tests/test_burst.py", HEAD + "def test_burst():\n    assert limiter.burst() == 9\n")
    red2 = _red(builder, "TASK-002")
    assert red2.authentic, red2.errors
    assert red2.payload["tests"]["failed"] == ["tests.test_burst::test_burst"]
    # A task may take its own Red again while the Change is in Declare: its record is not a sibling's.
    again = _red(builder, "TASK-001")
    assert again.authentic, again.errors
    assert again.payload["tests"]["failed"] == ["tests.test_cooldown::test_cooldown"]


def test_tasks_that_name_their_test_files_are_read_apart_in_any_order(tmp_path: Path, repo_root: Path):
    """Both test files written first, TASK-002's Red taken first: its allowed_paths name its own file, so
    it never reads TASK-001's failing test as its own."""
    builder = _two_tasks(tmp_path, repo_root, own=True)
    write(tmp_path / "tests/test_cooldown.py", HEAD + COOLDOWN)
    write(tmp_path / "tests/test_burst.py", HEAD + BURST)
    second = _red(builder, "TASK-002")
    assert second.payload["result"] == "already-green" and second.payload["test_files"] == ["tests/test_burst.py"]
    assert _red(builder, "TASK-001").authentic


def test_a_cancelled_siblings_red_holds_no_test(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    write(tmp_path / "tests/test_cooldown.py", HEAD + COOLDOWN)
    assert _red(builder, "TASK-001").authentic
    # 3.4 П9: cancelled is the human's verdict in the Change's journal, not a status.
    from deltafuse.core.decide import apply_decision

    apply_decision(builder.change_dir, status="cancelled", task="TASK-001", note="not needed")
    assert _red(builder, "TASK-002").authentic
