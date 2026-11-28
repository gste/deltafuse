"""3.4 П3 step 5: Green runs the frozen Red tests on their own, and the product must change (section 5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core import gates
from deltafuse.core.evidence import EvidenceRunError, run_evidence
from tests.fixtures.evidence_kit import maven_turn, mvn_available, write  # noqa: F401 - a fixture
from tests.unit.test_p3_red import maven_product, python_product

needs_maven = pytest.mark.skipif(not mvn_available(), reason="needs Maven (offline) on PATH")

ENV_TEST = (
    "import os\nimport calc\n\n"
    "def test_adds():\n    if os.environ.get('CALC_READY'):\n        return\n    assert calc.add(2, 3) == 5\n"
)


def _green_requirement(change_dir: Path):
    ctx = gates.Ctx(change_dir)
    return gates._implemented_green(ctx)


def test_green_passes_the_frozen_tests_after_the_product_changed(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert outcome.authentic, outcome.errors
    payload = outcome.payload
    assert payload["result"] == "passed" and payload["product_changed"] == ["src/calc.py"]
    assert payload["tests"]["passed"] == ["tests.test_task_001::test_adds"]
    assert "tests/test_task_001.py::test_adds" in payload["command"]
    assert _green_requirement(builder.change_dir) is None


def test_a_green_without_a_product_change_is_refused(tmp_path: Path, repo_root: Path, monkeypatch):
    """B-5: the test passes because of an environment variable, and no product file changed."""
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", ENV_TEST)
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    monkeypatch.setenv("CALC_READY", "1")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not outcome.authentic
    assert outcome.payload["result"] == "passed" and outcome.payload["product_changed"] == []
    assert any("without a change of the product" in e for e in outcome.errors)
    found = _green_requirement(builder.change_dir)
    assert found is not None and any("B-5" in e for e in found.errors)


def test_another_tasks_change_outside_this_tasks_paths_does_not_count(tmp_path: Path, repo_root: Path, monkeypatch):
    write(tmp_path / "src" / "fee.py", "RATE = 1\n")
    builder = python_product(tmp_path, repo_root, tasks=(
        {"id": "TASK-001", "allowed_paths": ["src/calc.py", "tests/test_task_001.py"]},
        {"id": "TASK-002", "allowed_paths": ["src/fee.py", "tests/test_task_002.py"]},
    ))
    write(tmp_path / "tests" / "test_task_001.py", ENV_TEST)
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    write(tmp_path / "src" / "fee.py", "RATE = 2\n")  # TASK-002's work
    monkeypatch.setenv("CALC_READY", "1")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not outcome.authentic and outcome.payload["product_changed"] == []


def test_a_frozen_test_that_does_not_pass_refuses_green(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a - b\n")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not outcome.authentic and outcome.payload["result"] == "failed"
    assert any("did not pass the tests Red froze" in e for e in outcome.errors)


def test_green_without_an_authentic_red_runs_nothing(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    with pytest.raises(EvidenceRunError, match="no authentic Red"):
        run_evidence(builder.change_dir, phase="green", task="TASK-001")


def test_a_rewritten_oracle_refuses_green(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    test = tmp_path / "tests" / "test_task_001.py"
    write(test, "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    write(test, "import calc\n\ndef test_adds():\n    assert True\n")
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return 0\n")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not outcome.authentic and any("frozen Red oracle" in e for e in outcome.errors)


_FIX_NEIGHBOUR = "package demo;\nimport org.junit.jupiter.api.Test;\nclass AaaFixTest {\n  @Test void fix() { Calc.offset = 0; }\n}\n"


@needs_maven
def test_maven_a_neighbour_that_fixes_the_oracle_by_a_static_does_not_help(tmp_path: Path, repo_root: Path, maven_turn):
    """Decision 4 of 3.4-java.md: the oracle runs on its own on the JVM too."""
    builder = maven_product(tmp_path, repo_root)
    calc = tmp_path / "src/main/java/demo/Calc.java"
    write(calc, "package demo;\npublic class Calc {\n  public static int offset = 1;\n"
                "  public int add(int a, int b) { return a + b - offset; }\n}\n")
    write(tmp_path / "src/test/java/demo/CalcTest.java",
          "package demo;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
          "class CalcTest {\n  @Test void adds() { assertEquals(5, new Calc().add(2, 3)); }\n}\n")
    red = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert red.authentic, red.errors
    write(tmp_path / "src/test/java/demo/AaaFixTest.java", _FIX_NEIGHBOUR)
    write(calc, "package demo;\npublic class Calc {\n  public static int offset = 1; // tuned\n"
                "  public int add(int a, int b) { return a + b - offset; }\n}\n")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not outcome.authentic and outcome.payload["result"] == "failed"
    assert "AaaFixTest" not in outcome.payload["command"]
    write(calc, "package demo;\npublic class Calc {\n  public static int offset = 0;\n"
                "  public int add(int a, int b) { return a + b - offset; }\n}\n")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["product_changed"] == ["src/main/java/demo/Calc.java"]
