"""3.4 П3 step 6: the whole suite, one run per manifest (sections 6, 7, 9)."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

from deltafuse.core import gates, test_runs
from deltafuse.core.evidence import run_evidence
from tests.fixtures.evidence_kit import write
from tests.unit.test_p3_red import python_product, pytest_tests

TEST_1 = "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n"
TEST_2 = "import calc\n\ndef test_subs():\n    assert calc.sub(3, 2) == 1\n"
STUBS = "def add(a, b):\n    raise NotImplementedError('todo')\n\ndef sub(a, b):\n    raise NotImplementedError('todo')\n"


def _two_tasks(tmp_path: Path, repo_root: Path, **workflow):
    write(tmp_path / "src" / "calc.py", STUBS)
    write(tmp_path / "tests" / "test_base.py", "def test_base():\n    assert True\n")
    builder = python_product(tmp_path, repo_root, tasks=("TASK-001", "TASK-002"))
    if workflow:
        cfg = tmp_path / ".deltafuse" / "config.yaml"
        data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        data["workflow"]["tests"].update(workflow)
        cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    return builder


def _act(outcome) -> None:
    assert outcome is not None and outcome.state == "missing" and outcome.act is not None, outcome
    outcome.act()


def _baseline(change_dir: Path) -> None:
    _act(gates._decomposed_baseline(gates.Ctx(change_dir)))
    assert gates._decomposed_baseline(gates.Ctx(change_dir)) is None


def _implement(tmp_path: Path, change_dir: Path, task: str, body: str) -> None:
    calc = tmp_path / "src" / "calc.py"
    name = "add" if task == "TASK-001" else "sub"
    calc.write_text(calc.read_text(encoding="utf-8").replace(
        f"def {name}(a, b):\n    raise NotImplementedError('todo')", f"def {name}(a, b):\n    {body}"), encoding="utf-8")
    assert run_evidence(change_dir, phase="green", task=task).authentic


def test_two_tasks_run_the_whole_suite_twice(tmp_path: Path, repo_root: Path):
    """B-4: baseline and final - not one regression per task."""
    builder = _two_tasks(tmp_path, repo_root)
    change = builder.change_dir
    _baseline(change)
    base = test_runs.baseline_record(change)
    assert base["role"] == "baseline" and base["result"] == "passed" and base["unexpected"] == []
    assert isinstance(base["duration_s"], float)
    write(tmp_path / "tests" / "test_task_001.py", TEST_1)
    assert run_evidence(change, phase="red", task="TASK-001").authentic
    write(tmp_path / "tests" / "test_task_002.py", TEST_2)
    assert run_evidence(change, phase="red", task="TASK-002").authentic
    _implement(tmp_path, change, "TASK-001", "return a + b")
    _implement(tmp_path, change, "TASK-002", "return a - b")
    ctx = gates.Ctx(change)
    assert "implemented.regression" not in [r.id for r in gates.requirements("implemented")]  # step 7
    _act(gates._implemented_suite(ctx))
    assert gates._implemented_suite(gates.Ctx(change)) is None
    assert gates._converged_suite(gates.Ctx(change)) is None  # the same tree: no new run
    assert len(test_runs.suite_records(change)) == 2


def test_a_run_on_request_counts_a_siblings_red_as_expected(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    change = builder.change_dir
    _baseline(change)
    write(tmp_path / "tests" / "test_task_001.py", TEST_1)
    assert run_evidence(change, phase="red", task="TASK-001").authentic
    write(tmp_path / "tests" / "test_task_002.py", TEST_2)
    assert run_evidence(change, phase="red", task="TASK-002").authentic
    _implement(tmp_path, change, "TASK-001", "return a + b")
    outcome = run_evidence(change, phase="suite")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["role"] == "run"
    assert outcome.payload["expected"] == ["tests.test_task_002::test_subs"] and outcome.payload["unexpected"] == []
    assert outcome.dest.parent.name == "suite" and outcome.dest.stem == outcome.payload["tree"]["code"][:16]


def test_a_broken_test_is_unexpected_and_named_to_the_worker(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    change = builder.change_dir
    _baseline(change)
    write(tmp_path / "tests" / "test_task_001.py", TEST_1)
    assert run_evidence(change, phase="red", task="TASK-001").authentic
    write(tmp_path / "tests" / "test_task_002.py", TEST_2)
    assert run_evidence(change, phase="red", task="TASK-002").authentic
    _implement(tmp_path, change, "TASK-001", "return a + b")
    _implement(tmp_path, change, "TASK-002", "return a - b")
    write(tmp_path / "tests" / "test_base.py", "import calc\n\ndef test_base():\n    assert calc.add(1, 1) == 3\n")
    ctx = gates.Ctx(change)
    _act(gates._implemented_suite(ctx))
    found = gates._implemented_suite(gates.Ctx(change))
    assert found is not None and found.state == "errors"
    assert any("tests.test_base::test_base" in e and "assertion" in e for e in found.errors)


def test_a_red_baseline_halts_for_the_human(tmp_path: Path, repo_root: Path):
    write(tmp_path / "tests" / "test_base.py", "def test_broken():\n    assert False\n")
    builder = python_product(tmp_path, repo_root)
    _act(gates._decomposed_baseline(gates.Ctx(builder.change_dir)))
    halt = gates._decomposed_baseline(gates.Ctx(builder.change_dir))
    assert halt is not None and halt.state == "human" and halt.halt == "blocked"
    assert "red before the Change" in halt.instruction
    assert any("tests.test_base::test_broken" in e for e in halt.errors)
    assert any(cmd and "--phase suite" in cmd for _id, _label, cmd in halt.choices)


def test_the_timeout_comes_from_the_baseline_and_names_the_key(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    change = builder.change_dir
    templates = test_runs.load(tmp_path)
    assert test_runs.timeout_for(change, templates, baseline=True) == test_runs.BASELINE_TIMEOUT
    _baseline(change)
    assert test_runs.timeout_for(change, templates) == 120  # max(120, 3 x a few seconds)
    write(tmp_path / "tests" / "test_task_001.py", "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    cfg = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["workflow"]["tests"]["timeout"] = 1
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    outcome = run_evidence(change, phase="red", task="TASK-001")
    assert not outcome.authentic and outcome.payload["red"] == "timeout"
    assert any("workflow.tests.timeout" in e and "baseline" in e for e in outcome.errors)


def test_a_template_edit_by_the_human_is_a_new_run(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    _baseline(builder.change_dir)
    cfg = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["workflow"]["tests"]["suite"] = f"{Path(sys.executable).as_posix()} -m pytest tests -q"
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert gates._decomposed_baseline(gates.Ctx(builder.change_dir)).state == "missing"


def test_next_shows_the_run_the_core_will_make(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root)
    waiting = gates._decomposed_baseline(gates.Ctx(builder.change_dir))
    assert waiting.run["template"] == "suite" and waiting.run["timeout"] == test_runs.BASELINE_TIMEOUT
    assert "--junitxml=.deltafuse/tmp/junit-suite.xml" in waiting.run["command"]


# --- preserves (section 7) -----------------------------------------------------------------------


def test_preserves_holds_on_four_conditions(tmp_path: Path, repo_root: Path):
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(tmp_path / "tests" / "test_other.py", "def test_other():\n    assert True\n")
    write(tmp_path / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    builder = python_product(tmp_path, repo_root)
    change = builder.change_dir
    assert any("baseline" in e for e in test_runs.preserves_errors(change, "TASK-001"))
    _baseline(change)
    found = test_runs.preserves_errors(change, "TASK-001")
    assert any("changed no product file" in e for e in found)
    assert any("no suite run on the current code" in e for e in found) is False  # the baseline is the current tree
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return sum((a, b))\n")  # a refactoring
    assert any("no suite run" in e for e in test_runs.preserves_errors(change, "TASK-001"))
    assert run_evidence(change, phase="suite").authentic
    assert test_runs.preserves_errors(change, "TASK-001") == []
    write(tmp_path / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) > 0\n")
    assert run_evidence(change, phase="suite").authentic
    found = test_runs.preserves_errors(change, "TASK-001")
    assert any("tests/test_calc.py (changed)" in e for e in found)
    (tmp_path / "tests" / "test_calc.py").unlink()
    assert run_evidence(change, phase="suite").authentic
    assert any("tests/test_calc.py (deleted)" in e for e in test_runs.preserves_errors(change, "TASK-001"))


def test_preserves_needs_the_suite_green(tmp_path: Path, repo_root: Path):
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(tmp_path / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    builder = python_product(tmp_path, repo_root)
    _baseline(builder.change_dir)
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a * b\n")
    assert not run_evidence(builder.change_dir, phase="suite").authentic
    assert any("not green" in e for e in test_runs.preserves_errors(builder.change_dir, "TASK-001"))


def test_pytest_tests_helper_is_the_kits():
    assert pytest_tests()["kind"] == "pytest"
