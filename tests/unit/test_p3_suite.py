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
    assert len(list((change / "evidence" / test_runs.SUITE_DIR).glob("*.yaml"))) == 2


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


def test_a_changed_test_of_the_base_is_named_to_the_worker_before_the_suite_runs(tmp_path: Path, repo_root: Path):
    """3.4 П5 (section 2.10, A-3): the baseline froze the tests the Change found; `implemented.suite` names the
    changed one before it runs the suite (it was found as an unexpected failure of the suite run)."""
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
    found = gates._implemented_suite(gates.Ctx(change))
    assert found is not None and found.state == "errors" and found.act is None  # nothing is run
    assert any("tests/test_base.py::test_base changed" in e for e in found.errors), found.errors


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


def test_preserves_holds_on_the_gate_manifest(tmp_path: Path, repo_root: Path):
    """3.4 П4 (section 2.4): the "before" is the `decomposed` gate's manifest; the product changed under the
    task's paths. The tests the Change found stand (`kept_tests_errors`, 3.4 П5: for every task, judged by
    `implemented.suite`). The suite before and after is `decomposed.baseline` and `implemented.suite`."""
    from tests.fixtures.change_builder import write_v4

    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    write(tmp_path / "tests" / "test_other.py", "def test_other():\n    assert True\n")
    write(tmp_path / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    builder = python_product(tmp_path, repo_root)
    change = builder.change_dir
    found = test_runs.preserves_errors(change, "TASK-001")
    assert len(found) == 1 and "changed no product file" in found[0], found
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return sum((a, b))\n")  # a refactoring
    assert test_runs.preserves_errors(change, "TASK-001") == []
    write(tmp_path / "tests" / "test_calc.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) > 0\n")
    assert test_runs.preserves_errors(change, "TASK-001") == []  # the tests are `implemented.suite`'s
    assert any("tests/test_calc.py (changed)" in e for e in test_runs.kept_tests_errors(change))
    (tmp_path / "tests" / "test_calc.py").unlink()
    assert any("tests/test_calc.py (deleted)" in e for e in test_runs.kept_tests_errors(change))
    # A test file a Red record of this Change froze is that task's, not one the Change found (owner's decision 6).
    write_v4(change, "red", "TASK-002", {"result": "expected-failure", "red": "authentic",
                                         "test_files": ["tests/test_calc.py"], "changed_paths": []})
    assert test_runs.kept_tests_errors(change) == []


def test_pytest_tests_helper_is_the_kits():
    assert pytest_tests()["kind"] == "pytest"
