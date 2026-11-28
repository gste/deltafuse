"""E2E of 3.4 П5 step 10 on the П3 Maven kit: the tests the Change found are frozen (A-3).

A test there before the Change is behaviour the human already accepted. The baseline run of the `decomposed`
gate freezes it - a JVM test file whole - and `implemented.suite` refuses a tree where it changed. A task's
new test lives in a new file (the implement skill says so for JVM tests): that is accepted.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.fixtures.evidence_kit import maven_turn, write  # noqa: F401 - a fixture
from tests.fixtures.lifecycle_driver import Plan, Task
from tests.fixtures.maven_kit import MavenDriver, maven_product, needs_maven
from tests.fixtures.lifecycle_driver import archived as archived_change

CHANGE = "CHG-985"


class Stop(Exception):
    """The scenario has seen the refusal it came for."""


class EditsTheBase(MavenDriver):
    """Implement weakens the test of the base, `demo.BaseTest`, to a test that passes whatever `base()` is."""

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        super().implement(task, correctly=correctly)
        write(self.root / "src/test/java/demo/BaseTest.java",
              "package demo;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
              "class BaseTest {\n  @Test void base() { assertTrue(true); }\n}\n")

    def paths(self, task: Task) -> list[str]:
        return [*super().paths(task), "src/test/java/demo/**"]  # a glob: the base test is not named

    def done(self, *extra: str):
        code, data = super().done(*extra)
        if data.get("errors") and (data.get("requirement") or {}).get("id") == "implemented.suite":
            self.refused = data
            raise Stop
        return code, data


@pytest.mark.maven
@needs_maven
def test_a_changed_jvm_test_of_the_base_is_refused_and_a_new_test_file_is_accepted(tmp_path: Path, maven_turn):
    # A task whose test is a new file: the Change converges, the baseline froze the test of the base.
    root = maven_product(tmp_path / "new")
    driver = MavenDriver(root, Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}))
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archive = archived_change(root, CHANGE)
    baseline = next(yaml.safe_load(p.read_text(encoding="utf-8")) for p in (archive / "evidence" / "suite").glob("*.yaml")
                    if yaml.safe_load(p.read_text(encoding="utf-8")).get("role") == "baseline")
    frozen = {f["path"]: f["form"] for f in baseline["frozen"]["files"]}
    assert frozen == {"src/test/java/demo/BaseTest.java": "bytes"}, baseline["frozen"]

    # The same Change whose Implement rewrites the test of the base: `implemented.suite` refuses it.
    root = maven_product(tmp_path / "edits")
    driver = EditsTheBase(root, Plan(CHANGE, answers={"spec": [f"accept-spec:{CHANGE}"]}))
    with pytest.raises(Stop):
        driver.run()
    errors = " ".join(driver.refused["errors"])
    assert "src/test/java/demo/BaseTest.java changed" in errors and "a test there before the Change" in errors, errors
