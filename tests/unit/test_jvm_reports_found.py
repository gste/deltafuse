"""The reports of a JVM build are read wherever its modules are.

Audit 2026-11-17 (FE-9): the Core looked for Surefire reports in `target/` and `*/target/`, and
for Failsafe reports in the root `target/` only. An integration test of a module was never read,
and a module two directories deep (`services/calc`) had no report at all: its honest Red was
"the runner reported no tests", with no documented way out.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from deltafuse.core import junit, test_reports as reports, test_runs
from deltafuse.core.evidence import run_evidence
from deltafuse.core.fsm import check_gate
from tests.fixtures.evidence_kit import (
    CALC_DONE,
    maven_module,
    maven_templates,
    maven_turn,  # noqa: F401 - a fixture
    mvn_available,
    pom,
    product,
    write,
)

needs_maven = pytest.mark.skipif(not mvn_available(), reason="needs Maven (offline) on PATH")
CASE = '<testsuite name="{cls}"><testcase name="adds" classname="{cls}"/></testsuite>'


def _xml(root: Path, rel: str, cls: str = "demo.CalcTest") -> Path:
    write(root / rel, CASE.format(cls=cls))
    return root / rel


@pytest.mark.parametrize("rel,test_id", [
    ("target/surefire-reports/TEST-demo.CalcTest.xml", "demo.CalcTest::adds"),
    ("target/failsafe-reports/TEST-demo.CalcTest.xml", "demo.CalcTest::adds"),
    ("b/target/surefire-reports/TEST-demo.CalcTest.xml", "b/demo.CalcTest::adds"),
    ("b/target/failsafe-reports/TEST-demo.CalcTest.xml", "b/demo.CalcTest::adds"),
    ("services/calc/target/surefire-reports/TEST-demo.CalcTest.xml", "services/calc/demo.CalcTest::adds"),
    ("services/calc/target/failsafe-reports/TEST-demo.CalcTest.xml", "services/calc/demo.CalcTest::adds"),
    ("build/test-results/test/TEST-demo.CalcTest.xml", "demo.CalcTest::adds"),
    ("apps/api/core/build/test-results/integrationTest/TEST-demo.CalcTest.xml", "apps/api/core/demo.CalcTest::adds"),
])
def test_a_report_is_read_from_any_module_of_the_build(tmp_path: Path, rel: str, test_id: str):
    _xml(tmp_path, rel)
    kind = "gradle" if "/build/" in f"/{rel}" else "maven"
    cases = junit.read_files(reports.jvm_report_files(tmp_path), kind=kind, root=tmp_path)
    assert {tid: c.red for tid, c in cases.items()} == {test_id: "passed"}


def test_only_reports_of_the_product_are_read_and_old_ones_are_removed_before_a_run(tmp_path: Path):
    old = _xml(tmp_path, "a/target/surefire-reports/TEST-demo.OldTest.xml", "demo.OldTest")
    _xml(tmp_path, "node_modules/lib/target/surefire-reports/TEST-demo.LibTest.xml", "demo.LibTest")
    _xml(tmp_path, ".git/target/surefire-reports/TEST-demo.GitTest.xml", "demo.GitTest")
    _xml(tmp_path, "b/target/classes/target/surefire-reports/TEST-demo.CopyTest.xml", "demo.CopyTest")
    found = [p.relative_to(tmp_path).as_posix() for p in reports.jvm_report_files(tmp_path)]
    assert found == ["a/target/surefire-reports/TEST-demo.OldTest.xml"]
    test_runs.clear_reports(tmp_path, test_runs.templates_of(maven_templates()))
    assert not old.exists()


@contextlib.contextmanager
def _written_in_declare(path: Path):
    """The test file is the task's: it appears after the decomposed gate (owner's decision 9). It waits outside the
    product, so no test file of the base is seen to go (3.4 П5: the tests the Change found are kept)."""
    import shutil
    import tempfile

    hidden = Path(tempfile.mkdtemp()) / path.name
    shutil.move(str(path), str(hidden))
    try:
        yield
    finally:
        shutil.move(str(hidden), str(path))


def _cycle(builder, root: Path, module: str, test_class: str):
    from deltafuse.core import gates

    pre = f"{module}/" if module else ""
    code_rel = f"{pre}src/main/java/demo/Calc.java"
    red = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert red.authentic, red.errors
    assert red.payload["tests"]["failed"] == [f"{pre}demo.{test_class}::adds"]
    assert check_gate(builder.change_dir, "declared") == []
    builder._core_advance("declared")
    write(root / code_rel, CALC_DONE)
    green = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert green.authentic, green.errors
    gates._implemented_suite(gates.Ctx(builder.change_dir)).act()  # what `done` runs
    assert gates._implemented_suite(gates.Ctx(builder.change_dir)) is None
    from deltafuse.core import test_runs as runs

    suite = runs.suite_record(builder.change_dir, root, runs.load(root))
    return red, green, suite


@needs_maven
def test_the_honest_cycle_of_a_module_two_directories_deep(tmp_path: Path, repo_root: Path, maven_turn):
    write(tmp_path / "pom.xml", pom("root", packaging="pom", modules=("services/calc",)))
    maven_module(tmp_path, "services/calc", artifact="calc", parent="root", parent_rel="../../pom.xml")
    with _written_in_declare(tmp_path / "services/calc/src/test/java/demo/CalcTest.java"):
        builder = product(tmp_path, repo_root, workflow={"code_roots": ["services/calc/src/**"],
                                                         "tests": maven_templates()},
                          allowed=["services/calc/src/main/java/demo/Calc.java",
                                   "services/calc/src/test/java/demo/CalcTest.java"])
    _cycle(builder, tmp_path, "services/calc", "CalcTest")


@needs_maven
def test_the_honest_cycle_of_a_failsafe_test_in_a_module(tmp_path: Path, repo_root: Path, maven_turn):
    write(tmp_path / "pom.xml", pom("root", packaging="pom", modules=("a", "b")))
    maven_module(tmp_path, "a", artifact="a", parent="root", done=True)
    maven_module(tmp_path, "b", artifact="b", parent="root", test_class="CalcIT", failsafe=True)
    verify = {"kind": "maven", "suite": "mvn -o -B -q verify",
              "select": "mvn -o -B -q verify -Dsurefire.failIfNoSpecifiedTests=false "
                        "-Dit.failIfNoSpecifiedTests=false -Dit.test={tests}"}
    with _written_in_declare(tmp_path / "b/src/test/java/demo/CalcIT.java"):
        builder = product(tmp_path, repo_root, workflow={"code_roots": ["a/src/**", "b/src/**"], "tests": verify},
                          allowed=["b/src/main/java/demo/Calc.java", "b/src/test/java/demo/CalcIT.java"])
    _red, _green, suite = _cycle(builder, tmp_path, "b", "CalcIT")
    assert sorted(suite["tests"]["passed"]) == ["a/demo.CalcTest::adds", "b/demo.CalcIT::adds"]
