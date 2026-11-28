"""3.4 П3 step 3: `workflow.tests`, the Core's own test commands, and their runs (section 3)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from deltafuse.core import test_runs
from deltafuse.core.config import human_settings_as_committed, validate_config
from deltafuse.core.test_runs import Target, config_errors, fill, jvm_target, templates_of, tests_arguments
from tests.fixtures.evidence_kit import maven_turn, mvn_available, pom, write  # noqa: F401 - a fixture

needs_maven = pytest.mark.skipif(not mvn_available(), reason="needs Maven (offline) on PATH")

MAVEN = {"kind": "maven", "suite": "mvn -B test",
         "select": "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"}
GRADLE = {"kind": "gradle", "suite": "./gradlew test --rerun", "select": "./gradlew test --rerun {tests}"}
PYTEST = {"kind": "pytest", "suite": "python -m pytest", "select": "python -m pytest {tests}"}


@pytest.mark.parametrize("raw", [MAVEN, GRADLE, PYTEST, {**PYTEST, "report": ["out"], "timeout": 900},
                                 {"check": "python {script}"}, {**MAVEN, "check": "python {script}"}])
def test_valid_templates(raw):
    assert config_errors(raw) == []
    assert templates_of(raw) is not None


@pytest.mark.parametrize("raw, needle", [
    ("mvn test", "must be a mapping"),
    ({**MAVEN, "kind": "npm"}, "kind"),
    ({**MAVEN, "suite": "mvn test -Dtest={tests}"}, "takes no {tests}"),
    ({**MAVEN, "select": "mvn test"}, "exactly once"),
    ({**MAVEN, "select": "mvn -Dtest={tests} -Dit.test={tests}"}, "exactly once"),
    ({**PYTEST, "select": "python -m pytest -k{tests}"}, "argument of its own"),
    ({**GRADLE, "select": "gradle test --tests={tests}"}, "argument of its own"),
    ({**MAVEN, "timeout": 0}, "positive"),
    ({**MAVEN, "report": ["../x"]}, "relative"),
    ({**MAVEN, "commands": "x"}, "unknown workflow.tests keys"),
    ({"check": "python check.py"}, "{script}"),
    ({"kind": "maven"}, "suite"),
])
def test_invalid_templates(raw, needle):
    errors = config_errors(raw)
    assert any(needle in e for e in errors), errors


def _config(root: Path, tests) -> None:
    path = root / ".deltafuse" / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"schema_version": 3, "workflow": {"tests": tests}}), encoding="utf-8")


def test_validate_config_reads_workflow_tests(tmp_path: Path):
    _config(tmp_path, {**MAVEN, "kind": "ant"})
    assert any("workflow.tests.kind" in e for e in validate_config(tmp_path))
    _config(tmp_path, MAVEN)
    assert not any("workflow.tests" in e for e in validate_config(tmp_path))


def test_the_templates_are_a_human_setting_read_as_committed(tmp_path: Path):
    """B-6: the Worker's uncommitted edit of `workflow.tests` does not decide how its evidence runs."""
    _config(tmp_path, MAVEN)
    for args in (("init", "-q"), ("add", "-A"), ("-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "-m", "c")):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    _config(tmp_path, {**MAVEN, "select": "mvn -B test -Dtest={tests} -Pfast"})
    with human_settings_as_committed(tmp_path):
        assert test_runs.load(tmp_path).select == tuple(MAVEN["select"].split())
    assert "-Pfast" in test_runs.load(tmp_path).select


def test_maven_methods_of_one_class_join_with_plus_and_classes_with_comma():
    targets = [jvm_target("demo.CalcTest::adds"), jvm_target("demo.CalcTest::subtracts"),
               jvm_target("demo.FeeTest::rounds")]
    assert tests_arguments("maven", targets) == ["demo.CalcTest#adds+subtracts,demo.FeeTest#rounds"]
    argv = fill(templates_of(MAVEN).select, "maven", targets)
    assert argv[-1] == "-Dtest=demo.CalcTest#adds+subtracts,demo.FeeTest#rounds"


def test_a_nested_test_selects_its_top_level_class_and_a_module_prefix_is_dropped():
    assert jvm_target("a/demo.CalcTest$Inner::deep") == Target("demo.CalcTest")
    assert jvm_target("a/demo.CalcTest::adds(int, int)[1]") == Target("demo.CalcTest", "adds")
    targets = [jvm_target("demo.CalcTest::adds"), jvm_target("demo.CalcTest$Inner::deep")]
    assert tests_arguments("maven", targets) == ["demo.CalcTest"]


def test_a_whole_class_wins_over_its_methods():
    assert tests_arguments("maven", [Target("demo.CalcTest"), Target("demo.CalcTest", "adds")]) == ["demo.CalcTest"]


def test_gradle_gets_a_pair_per_test():
    targets = [Target("demo.CalcTest", "adds"), Target("demo.FeeTest", "rounds"), Target("demo.TaxTest")]
    assert tests_arguments("gradle", targets) == [
        "--tests", "demo.CalcTest.adds", "--tests", "demo.FeeTest.rounds", "--tests", "demo.TaxTest"]
    argv = fill(templates_of(GRADLE).select, "gradle", targets)
    assert argv[:3] == ["./gradlew", "test", "--rerun"] and argv[3:5] == ["--tests", "demo.CalcTest.adds"]


def test_pytest_gets_node_ids():
    targets = [Target("tests/test_calc.py", "test_adds"), Target("tests/test_fee.py", "TestFee::test_rounds"),
               Target("tests/test_tax.py")]
    assert tests_arguments("pytest", targets) == [
        "tests/test_calc.py::test_adds", "tests/test_fee.py::TestFee::test_rounds", "tests/test_tax.py"]


def test_more_than_fifty_tests_are_selected_by_class_or_file():
    many = [Target(f"demo.C{i % 3}Test", f"m{i}") for i in range(60)]
    assert tests_arguments("maven", many) == ["demo.C0Test,demo.C1Test,demo.C2Test"]
    files = [Target(f"tests/test_{i % 2}.py", f"test_{i}") for i in range(51)]
    assert tests_arguments("pytest", files) == ["tests/test_0.py", "tests/test_1.py"]


def test_nothing_to_select_is_refused():
    with pytest.raises(test_runs.TestRunError):
        tests_arguments("maven", [])


def test_the_core_adds_only_report_options():
    assert test_runs.report_options("maven", None) == ["-DtrimStackTrace=false"]
    assert test_runs.report_options("gradle", None) == []
    assert test_runs.report_options("pytest", ".deltafuse/tmp/junit-x.xml") == [
        "--junitxml=.deltafuse/tmp/junit-x.xml", "--tb=long", "-p", "no:cacheprovider"]


def test_old_reports_are_removed_before_a_run(tmp_path: Path):
    (tmp_path / "pom.xml").write_text("<project/>", encoding="utf-8")
    old = tmp_path / "target" / "surefire-reports" / "TEST-demo.OldTest.xml"
    write(old, "<testsuite/>")
    keep = tmp_path / "target" / "surefire-reports" / "demo.OldTest.txt"
    write(keep, "x")
    test_runs.clear_reports(tmp_path, templates_of(MAVEN))
    assert not old.exists() and keep.exists()


def test_a_pytest_select_run_reads_its_report_back(tmp_path: Path, monkeypatch):
    write(tmp_path / "tests" / "test_calc.py",
          "import pytest\n\ndef test_ok():\n    assert True\n\ndef test_no():\n    assert 1 == 2\n\n"
          "@pytest.mark.parametrize('x', [1, 2])\ndef test_p(x):\n    assert x\n")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:junitxml")  # dropped: it would leave no report
    templates = templates_of({**PYTEST, "select": f"{sys.executable} -m pytest {{tests}}"})
    argv = fill(templates.select, "pytest", [Target("tests/test_calc.py", "test_no"), Target("tests/test_calc.py", "test_p")])
    got = test_runs.run(tmp_path, argv, templates, timeout=120, label="red-TASK-001")
    assert got.exit_code == 1
    assert {tid: c.red for tid, c in got.cases.items()} == {"tests.test_calc::test_no": "assertion",
                                                             "tests.test_calc::test_p": "passed"}
    assert got.report_files == [".deltafuse/tmp/junit-red-TASK-001.xml"]
    assert "--junitxml=.deltafuse/tmp/junit-red-TASK-001.xml" in got.command
    assert str(tmp_path) not in " ".join(got.command)


def test_a_check_template_runs_the_check_file(tmp_path: Path):
    write(tmp_path / "checks" / "docs_check.py", "raise SystemExit(3)\n")
    templates = templates_of({"check": f"{sys.executable} {{script}}"})
    got = test_runs.run_check(tmp_path, "checks/docs_check.py", templates, timeout=60)
    assert got.exit_code == 3 and got.command[-1] == "checks/docs_check.py" and not got.reported


_NESTED = """package demo;
import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import static org.junit.jupiter.api.Assertions.*;
@DisplayName("Calculator works")
class CalcTest {
  @Test void adds() { assertEquals(5, new Calc().add(2, 3)); }
  @Test void other() { assertEquals(1, 1); }
  @ParameterizedTest @CsvSource({"1,1", "2,2"}) void same(int a, int b) { assertEquals(a, b); }
  @Nested class Inner { @Test void deep() { assertEquals(1, 1); } }
}
"""


@needs_maven
def test_maven_select_with_a_nested_and_a_parametrized_test_reads_back_by_id(tmp_path: Path, maven_turn):
    params = ('<dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter-params</artifactId>'
              '<version>5.12.2</version><scope>test</scope></dependency></dependencies>')
    write(tmp_path / "pom.xml", pom("demo").replace("</dependencies>", params, 1))
    write(tmp_path / "src/main/java/demo/Calc.java",
          'package demo;\npublic class Calc {\n  public int add(int a, int b) { throw new UnsupportedOperationException("todo"); }\n}\n')
    write(tmp_path / "src/test/java/demo/CalcTest.java", _NESTED)
    templates = templates_of({**MAVEN, "select": "mvn -o -B -q test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"})
    targets = [jvm_target("demo.CalcTest::adds"), jvm_target("demo.CalcTest::same(int, int)[1]")]
    got = test_runs.run(tmp_path, fill(templates.select, "maven", targets), templates, timeout=600, label="x")
    assert {tid: c.red for tid, c in got.cases.items()} == {"demo.CalcTest::adds": "product", "demo.CalcTest::same": "passed"}
    assert got.cases["demo.CalcTest::adds"].frame == "src/main/java/demo/Calc.java:3"
    nested = [jvm_target("demo.CalcTest$Inner::deep")]
    got = test_runs.run(tmp_path, fill(templates.select, "maven", nested), templates, timeout=600, label="y")
    assert got.cases["demo.CalcTest$Inner::deep"].red == "passed"
    assert "-DtrimStackTrace=false" in got.command
