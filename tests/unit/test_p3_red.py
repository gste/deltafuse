"""3.4 П3 step 4: Red on the classifier (sections 2.4 and 4).

The Core takes the task's test files from the difference of the `decomposed` manifest and the disk,
runs them with the human's `select`, and judges each test by what threw and where.
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core.evidence import EvidenceRunError, run_evidence
from deltafuse.core.fsm import check_gate
from tests.fixtures.evidence_kit import maven_turn, mvn_available, pom, product, write  # noqa: F401 - a fixture

needs_maven = pytest.mark.skipif(not mvn_available(), reason="needs Maven (offline) on PATH")


def pytest_tests() -> dict:
    py = Path(sys.executable).as_posix()
    return {"kind": "pytest", "suite": f"{py} -m pytest tests", "select": f"{py} -m pytest {{tests}}"}


def maven_tests() -> dict:
    return {"kind": "maven", "suite": "mvn -o -B -q test",
            "select": "mvn -o -B -q test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"}


CALC = "def add(a, b):\n    raise NotImplementedError('todo')\n"
CONFTEST = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))\n"


def python_product(root: Path, repo_root: Path, **kw):
    if not (root / "src" / "calc.py").exists():
        write(root / "src" / "calc.py", CALC)
    write(root / "tests" / "conftest.py", CONFTEST)
    return product(root, repo_root, allowed=["src/calc.py", "tests/test_task_001.py", "tests/test_task_002.py"],
                   workflow={"tests": pytest_tests()}, **kw)


def _red(change_dir: Path, task: str = "TASK-001"):
    return run_evidence(change_dir, phase="red", task=task)


def test_a_stub_that_throws_in_the_product_is_an_authentic_red(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    outcome = _red(builder.change_dir)
    assert outcome.authentic, outcome.errors
    payload = outcome.payload
    assert payload["schema_version"] == 4 and payload["result"] == "expected-failure" and payload["red"] == "authentic"
    assert payload["test_files"] == ["tests/test_task_001.py"]
    assert payload["tests"]["failed"] == ["tests.test_task_001::test_adds"]
    case = payload["tests"]["cases"][0]
    assert case["red"] == "product" and case["frame"] == "src/calc.py:2" and case["type"] == "NotImplementedError"
    assert "--junitxml=.deltafuse/tmp/junit-red-TASK-001.xml" in payload["command"]
    assert payload["red_oracle_tests"]["tests"][0]["test"] == "test_adds"
    assert check_gate(builder.change_dir, "declared") == []


def test_a_test_calling_what_the_product_lacks_is_refused_and_names_the_stub(tmp_path: Path, repo_root: Path):
    """Owner's decision 3: an AttributeError on the test's own line is not Red - a stub is needed."""
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_cooldown():\n    assert calc.cooldown() == 1\n")
    outcome = _red(builder.change_dir)
    assert not outcome.authentic
    assert outcome.payload["result"] == "blocked" and outcome.payload["red"] == "test-code"
    why = " ".join(outcome.errors)
    assert "AttributeError" in why and "tests/test_task_001.py:4" in why and "stub" in why
    errs = check_gate(builder.change_dir, "declared")
    assert any("test-code" in e and "AttributeError" in e for e in errs), errs


def test_an_assertion_is_red_and_a_passing_test_is_already_green(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    test = tmp_path / "tests" / "test_task_001.py"
    write(test, "def test_value():\n    assert 1 == 2\n")
    assert _red(builder.change_dir).payload["red"] == "authentic"
    write(test, "def test_value():\n    assert 1 == 1\n")
    outcome = _red(builder.change_dir)
    assert outcome.authentic and outcome.payload["result"] == "already-green"


def test_a_fixture_error_is_not_run(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py",
          "import pytest\n\n@pytest.fixture\ndef db():\n    raise RuntimeError('no db')\n\ndef test_x(db):\n    assert False\n")
    outcome = _red(builder.change_dir)
    assert not outcome.authentic and outcome.payload["red"] == "not-run"


def test_red_without_a_test_written_since_decomposed_runs_nothing(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    with pytest.raises(EvidenceRunError, match="wrote no test"):
        _red(builder.change_dir)
    assert not (builder.change_dir / "evidence" / "red" / "TASK-001.yaml").exists()


def test_a_test_committed_before_decomposed_is_not_the_tasks(tmp_path: Path, repo_root: Path):
    """Owner's decision 9: the task's tests are written or changed after `decomposed`."""
    write(tmp_path / "tests" / "test_old.py", "def test_old():\n    assert False\n")
    builder = python_product(tmp_path, repo_root)
    with pytest.raises(EvidenceRunError, match="wrote no test"):
        _red(builder.change_dir)


def test_a_siblings_red_test_is_not_this_tasks(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root, tasks=("TASK-001", "TASK-002"))
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_one():\n    assert calc.add(1, 1) == 2\n")
    assert _red(builder.change_dir, "TASK-001").authentic
    write(tmp_path / "tests" / "test_task_002.py", "def test_two():\n    assert 2 == 3\n")
    outcome = _red(builder.change_dir, "TASK-002")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["tests"]["failed"] == ["tests.test_task_002::test_two"]


def test_the_cli_takes_no_command(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "def test_v():\n    assert 1 == 2\n")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(["evidence", str(builder.change_dir), "--phase", "red", "--task", "TASK-001"])
    assert code == 0, out.getvalue()
    record = yaml.safe_load((builder.change_dir / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert record["red"] == "authentic"


def test_a_product_without_templates_is_told_what_the_human_adds(tmp_path: Path, repo_root: Path):
    builder = product(tmp_path, repo_root, workflow={"tests": None})
    with pytest.raises(EvidenceRunError, match="workflow.tests"):
        _red(builder.change_dir)


def test_the_do_command_names_no_test_command(tmp_path: Path, repo_root: Path):
    from deltafuse.core.protocol import next_payload

    builder = python_product(tmp_path, repo_root)
    data, _ = next_payload(builder.change_dir)
    assert data["requirement"]["id"] == "declared.red"
    assert data["do"][0].endswith("--phase red --task TASK-001")


def test_a_docs_task_red_runs_its_check_file(tmp_path: Path, repo_root: Path):
    """Owner's decision 7: docs/ops write a check file; the Core runs it by `workflow.tests.check`."""
    py = Path(sys.executable).as_posix()
    builder = product(tmp_path, repo_root, workflow={"tests": {"check": f"{py} {{script}}"}})
    (builder.change_dir / "change.yaml").write_text(
        (builder.change_dir / "change.yaml").read_text(encoding="utf-8") + "route: ops\n", encoding="utf-8")
    with pytest.raises(EvidenceRunError, match="check file"):
        _red(builder.change_dir)
    write(builder.change_dir / "checks" / "TASK-001.py",
          "from pathlib import Path\nraise SystemExit(0 if Path('docs/ops/runbook.md').is_file() else 1)\n")
    outcome = _red(builder.change_dir)
    assert outcome.payload["result"] == "expected-failure" and outcome.payload["red"] == "authentic"
    assert outcome.payload["red_oracle_tests"]["files"][0]["path"].endswith("checks/TASK-001.py")


# --- Maven ------------------------------------------------------------------------------------

FIXTURES = ("package demo;\nclass Fixtures {\n  static void connect() { throw new IllegalStateException(\"Connection refused\"); }\n}\n")


def maven_product(root: Path, repo_root: Path):
    write(root / "pom.xml", pom("demo"))
    write(root / "src/main/java/demo/Calc.java",
          'package demo;\npublic class Calc {\n  public int add(int a, int b) { throw new UnsupportedOperationException("todo"); }\n}\n')
    return product(root, repo_root, allowed=["src/main/java/demo/Calc.java", "src/test/java/demo/**"],
                   workflow={"tests": maven_tests(), "code_roots": ["src/**", "pom.xml"]})


@needs_maven
def test_maven_connection_refused_is_refused_and_a_stub_is_red(tmp_path: Path, repo_root: Path, maven_turn):
    """B-5: an environment failure thrown from a test helper is not Red; the stub in the product is."""
    builder = maven_product(tmp_path, repo_root)
    write(tmp_path / "src/test/java/demo/Fixtures.java", FIXTURES)
    test = tmp_path / "src/test/java/demo/CalcTest.java"
    write(test, "package demo;\nimport org.junit.jupiter.api.Test;\n"
                "class CalcTest {\n  @Test void adds() { Fixtures.connect(); }\n}\n")
    outcome = _red(builder.change_dir)
    assert not outcome.authentic and outcome.payload["red"] == "test-code"
    why = " ".join(outcome.errors)
    assert "Connection refused" in why and "src/test/java/demo/Fixtures.java:3" in why
    write(test, "package demo;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
                "class CalcTest {\n  @Test void adds() { assertEquals(5, new Calc().add(2, 3)); }\n}\n")
    outcome = _red(builder.change_dir)
    assert outcome.authentic, outcome.errors
    assert outcome.payload["tests"]["cases"][0]["frame"] == "src/main/java/demo/Calc.java:3"
    assert "-Dtest=demo.CalcTest" in outcome.payload["command"] and "-DtrimStackTrace=false" in outcome.payload["command"]


@needs_maven
def test_maven_a_framework_failure_is_outside(tmp_path: Path, repo_root: Path, maven_turn):
    builder = maven_product(tmp_path, repo_root)
    write(tmp_path / "src/test/java/demo/CalcTest.java",
          "package demo;\nimport org.junit.jupiter.api.Test;\nclass CalcTest {\n  @Test void adds(String nobody) { }\n}\n")
    outcome = _red(builder.change_dir)
    assert not outcome.authentic and outcome.payload["red"] == "outside"
    assert "ParameterResolutionException" in " ".join(outcome.errors)
