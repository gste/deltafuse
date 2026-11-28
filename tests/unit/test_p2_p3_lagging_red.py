"""3.4 П2+П3 seam: a lagging Change's Red during another Change's suite run.

Two Changes are live in one tree (П2: each judged by its own write set). The whole suite runs on that
tree, so one Change's suite sees the other's frozen Red tests failing until that Change records its
Green. П3, section 6: a frozen Red test of a live task without an authentic Green is an expected
failure, not a regression ("чужой Red ожидаем") - the other Change's too. Only the Change's own
lagging Reds keep its `implemented` gate open.
"""

from __future__ import annotations

from pathlib import Path

from deltafuse.core import gates, test_runs
from deltafuse.core.evidence import run_evidence
from tests.fixtures.change_builder import MockChangeBuilder
from tests.fixtures.evidence_kit import write
from tests.unit.test_p3_red import python_product

STUBS = "def add(a, b):\n    raise NotImplementedError('todo')\n\ndef sub(a, b):\n    raise NotImplementedError('todo')\n"
TEST_ADD = "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n"
TEST_SUB = "import calc\n\ndef test_subs():\n    assert calc.sub(3, 2) == 1\n"
OTHER_RED = "tests.test_task_002::test_subs"


def _act(outcome) -> None:
    assert outcome is not None and outcome.state == "missing" and outcome.act is not None, outcome
    outcome.act()


def _other(root: Path) -> Path:
    """A second live Change, to Decompose, whose one task owns `sub` and its test."""
    builder = (
        MockChangeBuilder(root, change_id="CHG-901", title="The other Change")
        .step_intake().step_analyze().step_specify()
        .step_decompose([{"id": "TASK-001", "slice": "system.core", "depends_on": [],
                          "allowed_paths": ["src/calc.py", "tests/test_task_002.py"]}])
    )
    return builder.change_dir


def _two_changes(tmp_path: Path, repo_root: Path) -> tuple[Path, Path]:
    write(tmp_path / "src" / "calc.py", STUBS)
    write(tmp_path / "tests" / "test_base.py", "def test_base():\n    assert True\n")
    mine = python_product(tmp_path, repo_root, change_id="CHG-900", tasks=("TASK-001",)).change_dir
    return mine, _other(tmp_path)


def _implement_add(root: Path) -> None:
    calc = root / "src" / "calc.py"
    calc.write_text(calc.read_text(encoding="utf-8").replace(
        "def add(a, b):\n    raise NotImplementedError('todo')", "def add(a, b):\n    return a + b"), encoding="utf-8")


def test_the_other_changes_frozen_red_is_expected_in_this_changes_suite(tmp_path: Path, repo_root: Path):
    mine, other = _two_changes(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", TEST_ADD)
    assert run_evidence(mine, phase="red", task="TASK-001").authentic
    write(tmp_path / "tests" / "test_task_002.py", TEST_SUB)
    assert run_evidence(other, phase="red", task="TASK-001").authentic  # the other Change only has its Red
    _implement_add(tmp_path)
    assert run_evidence(mine, phase="green", task="TASK-001").authentic

    _act(gates._implemented_suite(gates.Ctx(mine)))
    record = test_runs.suite_record(mine, tmp_path, test_runs.load(tmp_path))
    assert record is not None
    assert record["expected"] == [OTHER_RED] and record["unexpected"] == [], record
    assert gates._implemented_suite(gates.Ctx(mine)) is None  # not a regression, and not this Change's Red


def test_this_changes_own_lagging_red_still_keeps_its_gate_open(tmp_path: Path, repo_root: Path):
    """The other Change's Red is expected; this Change's own Red without a Green is not done."""
    mine, other = _two_changes(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", TEST_ADD)
    assert run_evidence(mine, phase="red", task="TASK-001").authentic
    _act(gates._implemented_suite(gates.Ctx(mine)))
    found = gates._implemented_suite(gates.Ctx(mine))
    assert found is not None and found.state == "errors"
    assert any("tests.test_task_001::test_adds" in e for e in found.errors), found.errors


def test_a_baseline_beside_a_lagging_red_of_another_change_is_green(tmp_path: Path, repo_root: Path):
    """The other Change declared first: this Change's baseline at `decomposed` runs the suite with the
    other's frozen Red failing in it - expected, not a suite red before the Change."""
    write(tmp_path / "src" / "calc.py", STUBS)
    write(tmp_path / "tests" / "test_base.py", "def test_base():\n    assert True\n")
    mine = python_product(tmp_path, repo_root, change_id="CHG-900", tasks=("TASK-001",)).change_dir
    other = _other(tmp_path)
    write(tmp_path / "tests" / "test_task_002.py", TEST_SUB)
    assert run_evidence(other, phase="red", task="TASK-001").authentic
    _act(gates._decomposed_baseline(gates.Ctx(mine)))
    base = test_runs.baseline_record(mine)
    assert base["expected"] == [OTHER_RED] and base["unexpected"] == [], base
    assert gates._decomposed_baseline(gates.Ctx(mine)) is None


def test_the_other_changes_red_is_no_longer_expected_once_it_is_green(tmp_path: Path, repo_root: Path):
    mine, other = _two_changes(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_002.py", TEST_SUB)
    assert run_evidence(other, phase="red", task="TASK-001").authentic
    assert test_runs.expected_failures(mine, tmp_path) == {OTHER_RED}
    calc = tmp_path / "src" / "calc.py"
    calc.write_text(calc.read_text(encoding="utf-8").replace(
        "def sub(a, b):\n    raise NotImplementedError('todo')", "def sub(a, b):\n    return a - b"), encoding="utf-8")
    assert run_evidence(other, phase="green", task="TASK-001").authentic
    assert test_runs.expected_failures(mine, tmp_path) == set()
