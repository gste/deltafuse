"""E2E on Maven (3.4 П3, section 13): a Worker that follows `next`/`done` on a JUnit 5 product.

The П9 driver with the Maven kit (tests/fixtures/maven_kit.py): `workflow.tests` of kind `maven`,
`mvn -o` against the local repository. The Core runs every test itself - the Worker asks for Red and
Green, and `done` runs the whole suite where a gate needs it. Skipped without Maven, a JDK or the
plugins offline.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.fixtures.evidence_kit import maven_turn, write  # noqa: F401 - a fixture
from tests.fixtures.lifecycle_driver import Plan, Task, git
from tests.fixtures.maven_kit import MAVEN_TESTS, MavenDriver, maven_product, needs_maven
from tests.fixtures.lifecycle_driver import archived as archived_change

pytestmark = [pytest.mark.maven, needs_maven]


class Stop(Exception):
    """The scenario has seen what it came for."""


def _plan(change: str, tasks: list[Task]) -> Plan:
    """The human accepts the specification when asked."""
    return Plan(change, tasks=tasks, answers={"spec": [f"accept-spec:{change}"]})


def _archived(root: Path, change: str) -> Path:
    return archived_change(root, change)


def _evidence(change_dir: Path, phase: str, task: str) -> dict:
    return yaml.safe_load((change_dir / "evidence" / phase / f"{task}.yaml").read_text(encoding="utf-8"))


def _suites(change_dir: Path) -> list[dict]:
    return [yaml.safe_load(p.read_text(encoding="utf-8"))
            for p in sorted((change_dir / "evidence" / "suite").glob("*.yaml"))]


def _stop_at(driver: MavenDriver, phase: str, seen: list[tuple[int, str]]) -> None:
    """Record the first `evidence --phase <phase>` and stop the walk there."""
    def evidence(ph, task, *, expect_ok=True):
        code, out = driver.cli("evidence", driver.change, "--phase", ph, "--task", task)
        if ph == phase:
            seen.append((code, out))
            raise Stop
        assert code == 0, out

    driver.evidence = evidence


def test_a_feature_of_one_task_goes_to_the_archive_with_two_suite_runs(tmp_path: Path, maven_turn):
    root = maven_product(tmp_path / "p")
    driver = MavenDriver(root, _plan("CHG-970", tasks=[Task("TASK-001", "")]))
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-970")
    red = _evidence(archived, "red", "TASK-001")
    assert red["red"] == "authentic", red
    [case] = red["tests"]["cases"]
    assert case["id"] == "demo.T001Test::works" and case["red"] == "product", case
    assert case["frame"] == "src/main/java/demo/Calc.java:4", case
    green = _evidence(archived, "green", "TASK-001")
    assert green["product_changed"] == ["src/main/java/demo/Calc.java"], green
    assert sorted(s["role"] for s in _suites(archived)) == ["baseline", "run"]


def test_two_tasks_run_the_suite_twice_and_a_run_on_request_counts_the_other_red_as_expected(
        tmp_path: Path, maven_turn):
    """B-4: 9 Maven runs and 5 full ones for two tasks in 3.3; now 2 Red, 2 Green and the full runs
    the gates need, made by the Core."""
    root = maven_product(tmp_path / "p")
    plan = _plan("CHG-971", tasks=[Task("TASK-001", ""), Task("TASK-002", "")])
    driver = MavenDriver(root, plan)
    asked: list[dict] = []
    original = driver.act

    def act(data):
        req = data.get("requirement") or {}
        extra = original(data)
        if req.get("id") == "implemented.green" and req.get("unit") == "TASK-001" and not asked:
            code, out = driver.cli("evidence", driver.change, "--phase", "suite")
            assert code == 0, out
            asked.append(max(_suites(driver.change), key=lambda s: s["timestamp"]))
        return extra

    driver.act = act
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    assert asked and asked[0]["expected"] == ["demo.T002Test::works"] and asked[0]["unexpected"] == [], asked
    archived = _archived(root, "CHG-971")
    suites = _suites(archived)
    assert sum(1 for s in suites if s["role"] == "baseline") == 1
    assert len(suites) == 3, suites  # the baseline, the one asked for, the final one - not one per task
    reds = [argv for argv in driver.commands if argv[:1] == ["evidence"] and "red" in argv]
    greens = [argv for argv in driver.commands if argv[:1] == ["evidence"] and "green" in argv]
    assert len(reds) == 2 and len(greens) == 2


def test_a_connection_refused_in_a_helper_is_refused_with_its_frame_then_a_stub_is_red(tmp_path: Path, maven_turn):
    """B-5: the Red the 3.3 Core accepted - the exception is thrown in test code, not the product."""
    root = maven_product(tmp_path / "p")
    write(root / "src/test/java/demo/Fixtures.java",
          "package demo;\nclass Fixtures {\n"
          "  static void connect() { throw new IllegalStateException(\"Connection refused\"); }\n}\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a test helper of the product")
    driver = MavenDriver(root, _plan("CHG-972", tasks=[Task("TASK-001", "")]))
    driver.oracle_body["TASK-001"] = "Fixtures.connect(); assertEquals(7, new Calc().op001());"
    refused: list[str] = []

    def evidence(phase, task, *, expect_ok=True):
        code, out = driver.cli("evidence", driver.change, "--phase", phase, "--task", task)
        if phase == "red" and code != 0 and not refused:
            refused.append(out)
            test = root / "src/test/java/demo/T001Test.java"
            test.write_text(test.read_text(encoding="utf-8").replace("Fixtures.connect(); ", ""), encoding="utf-8")
            code, out = driver.cli("evidence", driver.change, "--phase", phase, "--task", task)
        assert code == 0 or not expect_ok, out

    driver.evidence = evidence
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    assert refused and "Connection refused" in refused[0], refused
    assert "src/test/java/demo/Fixtures.java:3" in refused[0] and "the test's own code" in refused[0], refused[0]
    assert _evidence(_archived(root, "CHG-972"), "red", "TASK-001")["tests"]["cases"][0]["red"] == "product"


def test_a_framework_failure_is_outside(tmp_path: Path, maven_turn):
    """JUnit cannot call the test: the exception has no frame of the project."""
    root = maven_product(tmp_path / "p")
    driver = MavenDriver(root, _plan("CHG-973", tasks=[Task("TASK-001", "")]))
    driver.oracle_body["TASK-001"] = "assertEquals(7, new Calc().op001()); }\n  @Test void needs(String nobody) {"
    seen: list[tuple[int, str]] = []
    _stop_at(driver, "red", seen)
    with pytest.raises(Stop):
        driver.run()
    [(code, out)] = seen
    assert code != 0 and "ParameterResolutionException" in out and "no frame of the project" in out, out


def test_a_green_without_a_change_of_the_product_is_refused(tmp_path: Path, maven_turn, monkeypatch):
    """B-5: the test passes from an environment variable, the product is as it was at Red."""
    root = maven_product(tmp_path / "p")
    driver = MavenDriver(root, _plan("CHG-974", tasks=[Task("TASK-001", "")]))
    driver.oracle_body["TASK-001"] = (
        "if (System.getenv(\"CALC_READY\") != null) return; assertEquals(7, new Calc().op001());")
    seen: list[tuple[int, str]] = []

    def implement(task, *, correctly=True):
        monkeypatch.setenv("CALC_READY", "1")  # the environment, not the product

    driver.implement = implement
    _stop_at(driver, "green", seen)
    with pytest.raises(Stop):
        driver.run()
    [(code, out)] = seen
    assert code != 0 and "Green without a change of the product" in out and "allowed_paths" in out, out


def test_nested_and_parametrized_tests_are_selected_and_read_back(tmp_path: Path, maven_turn):
    params = ('<dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter-params</artifactId>'
              '<version>5.12.2</version><scope>test</scope></dependency></dependencies>')
    root = maven_product(tmp_path / "p")
    pom = root / "pom.xml"
    pom.write_text(pom.read_text(encoding="utf-8").replace("</dependencies>", params, 1), encoding="utf-8")
    git(root, "commit", "-q", "-a", "--no-verify", "-m", "params")
    driver = MavenDriver(root, _plan("CHG-975", tasks=[Task("TASK-001", "")]))
    driver.oracle_body["TASK-001"] = (
        "assertEquals(7, new Calc().op001()); }\n"
        "  @org.junit.jupiter.params.ParameterizedTest @org.junit.jupiter.params.provider.ValueSource(ints = {1, 2})\n"
        "  void each(int x) { assertEquals(7, new Calc().op001()); }\n"
        "  @org.junit.jupiter.api.Nested class Inner { @Test void deep() { assertEquals(7, new Calc().op001()); }")
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-975")
    red = _evidence(archived, "red", "TASK-001")
    assert sorted(red["tests"]["failed"]) == [
        "demo.T001Test$Inner::deep", "demo.T001Test::each", "demo.T001Test::works"], red["tests"]
    green = _evidence(archived, "green", "TASK-001")
    assert sorted(green["tests"]["passed"]) == sorted(red["tests"]["failed"]), green["tests"]


def test_a_task_in_one_module_of_two(tmp_path: Path, maven_turn):
    """A reactor: the selection reaches both modules (the other has no such test), the frame is the
    module's product file, and the whole suite holds the other module's test."""
    root = maven_product(tmp_path / "p", module="core")
    driver = MavenDriver(root, _plan("CHG-978", tasks=[Task("TASK-001", "")]), module="core")
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-978")
    red = _evidence(archived, "red", "TASK-001")
    [case] = red["tests"]["cases"]
    assert case["red"] == "product" and case["frame"] == "core/src/main/java/demo/Calc.java:4", case
    green = _evidence(archived, "green", "TASK-001")
    assert green["product_changed"] == ["core/src/main/java/demo/Calc.java"], green
    [baseline] = [s for s in _suites(archived) if s["role"] == "baseline"]
    # A reactor names each test by its module.
    assert "lib/other.OtherTest::two" in baseline["tests"]["passed"], baseline["tests"]


def test_a_red_baseline_halts_for_the_human_at_decomposed(tmp_path: Path, maven_turn):
    broken = ("package demo;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
              "class BaseTest {\n  @Test void base() { assertEquals(2, new Calc().base()); }\n}\n")
    root = maven_product(tmp_path / "p", base_test=broken)
    driver = MavenDriver(root, _plan("CHG-976", tasks=[Task("TASK-001", "")]))
    final = driver.run()
    assert final["halt"]["kind"] == "blocked", final
    assert final["requirement"]["id"] == "decomposed.baseline", final
    assert "demo.BaseTest::base" in final["halt"]["prompt"], final


def test_a_timeout_names_the_key(tmp_path: Path, maven_turn):
    root = maven_product(tmp_path / "p", tests={**MAVEN_TESTS, "timeout": 1})
    driver = MavenDriver(root, _plan("CHG-977", tasks=[Task("TASK-001", "")]))
    final = driver.run()
    assert final["halt"]["kind"] == "blocked" and final["requirement"]["id"] == "decomposed.baseline", final
    assert "workflow.tests.timeout" in final["halt"]["prompt"], final
