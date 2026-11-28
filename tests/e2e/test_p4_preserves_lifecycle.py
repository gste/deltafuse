"""E2E of 3.4 П4: a Change that changes no behaviour, walked by a Worker that follows `next` and `done`.

The П9 driver (tests/fixtures/lifecycle_driver.py) on the kit's Python product, and the П3 Maven kit for a
dependency update (`pom.xml` in `workflow.code_roots`). A `preserves` task writes no test: no Red, no Green -
the whole suite before (`decomposed.baseline`) and after (`implemented.suite`), the product changed under
its paths and the tests the Change found kept (`implemented.preserves`). No Red is forged anywhere, and every
`done` exits 0 but the refusals a scenario plans.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from deltafuse.core.receipts import records
from tests.fixtures.evidence_kit import maven_turn  # noqa: F401 - a fixture
from tests.fixtures.lifecycle_driver import Driver, Plan, Task, product
from tests.fixtures.maven_kit import MavenDriver, maven_product, needs_maven
from tests.fixtures.lifecycle_driver import archived as archived_change

GUARD = "from pathlib import Path\n\n\ndef test_x_is_one():\n    assert 'X = 1' in Path('src/calc.py').read_text()\n"


def _archived(root: Path, change: str) -> Path:
    return archived_change(root, change)


def _suites(change_dir: Path) -> list[dict[str, Any]]:
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((change_dir / "evidence" / "suite").glob("*.yaml"))]


def _no_red_or_green(change_dir: Path) -> None:
    assert not list((change_dir / "evidence").glob("red/*.yaml")) and not list((change_dir / "evidence").glob("green/*.yaml"))


def test_a_refactoring_goes_from_intake_to_the_archive_without_the_human(tmp_path: Path):
    root = product(tmp_path / "p")
    plan = Plan("CHG-981", intent="refactor", spec_change=False, claim_kind="constraint",
                tasks=[Task("TASK-001", "TOTAL = 0", delta="preserves")])
    driver = Driver(root, plan)
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-981")
    assert driver.halts == [] and not [argv for argv in driver.commands if argv[0] == "decide"]
    assert set(driver.done_exits) == {0}, driver.done_exits
    _no_red_or_green(archived)
    assert not list((root / "tests").glob("test_task_*.py"))
    assert sorted(s["role"] for s in _suites(archived)) == ["baseline", "run"]  # before and after, once each
    task = yaml.safe_load((archived / "tasks" / "TASK-001.md").read_text(encoding="utf-8").split("---")[1])
    assert task["requirement_delta"] == "preserves" and task["allowed_paths"] == ["src/calc.py"]


def test_a_mixed_change_passes_one_spec_gate(tmp_path: Path):
    """Owner's decision 6: a task that changes a requirement and one that keeps the behaviour, one Change."""
    root = product(tmp_path / "p")
    plan = Plan("CHG-982", tasks=[Task("TASK-001", "FEATURE = True"),
                                  Task("TASK-002", "HELPER = 1", delta="preserves", file="src/ops.py",
                                       ref="docs/spec/core.md#REQ-01")],
                routes=["system.core", "system.core"], answers={"spec": ["accept-spec:CHG-982"]})
    driver = Driver(root, plan)
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-982")
    assert driver.halts == [{"kind": "spec", "requirement": "specified.verdict"}]
    assert set(driver.done_exits) == {0}, driver.done_exits
    assert (archived / "evidence" / "red" / "TASK-001.yaml").is_file()
    assert not (archived / "evidence" / "red" / "TASK-002.yaml").exists()
    assert (root / "src" / "ops.py").read_text(encoding="utf-8") == "HELPER = 1\n"


class Breaking(Driver):
    """A refactoring that changes what a test of the product checks, or the test itself."""

    def __init__(self, root: Path, plan: Plan, *, edit_test: bool) -> None:
        super().__init__(root, plan)
        self.edit_test = edit_test
        self.refused: dict[str, Any] | None = None

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        calc = self.root / "src" / "calc.py"
        calc.write_text(calc.read_text(encoding="utf-8").replace("X = 1", "X = 2"), encoding="utf-8")
        if self.edit_test:
            guard = self.root / "tests" / "test_guard.py"
            guard.write_text(guard.read_text(encoding="utf-8").replace("X = 1", "X = 2"), encoding="utf-8")

    def done(self, *extra: str) -> tuple[int, dict[str, Any]]:
        code, data = super().done(*extra)
        if code == 1 and self.refused is None:
            self.refused = data
            raise StopIteration
        return code, data


def _breaking(tmp_path: Path, *, edit_test: bool) -> Breaking:
    root = product(tmp_path / "p")
    (root / "tests" / "test_guard.py").write_text(GUARD, encoding="utf-8")
    from tests.fixtures.lifecycle_driver import git

    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a test that guards X")
    plan = Plan("CHG-983", intent="refactor", spec_change=False, claim_kind="constraint",
                tasks=[Task("TASK-001", "", delta="preserves")])
    driver = Breaking(root, plan, edit_test=edit_test)
    with pytest.raises(StopIteration):
        driver.run()
    _no_red_or_green(driver.change)
    return driver


def test_a_refactoring_that_breaks_a_test_is_stopped_by_the_suite(tmp_path: Path):
    driver = _breaking(tmp_path, edit_test=False)
    refused = driver.refused
    assert refused["requirement"]["id"] == "implemented.suite", refused
    assert any("tests.test_guard::test_x_is_one" in e for e in refused["errors"]), refused["errors"]


def test_a_refactoring_that_edits_a_test_is_stopped_by_the_frozen_tests(tmp_path: Path):
    """3.4 П5 (section 2.10): "the tests the Change found are in place" is one definition for every task, judged by
    `implemented.suite` before the suite runs (it was `implemented.preserves`'s second condition)."""
    driver = _breaking(tmp_path, edit_test=True)
    refused = driver.refused
    assert refused["requirement"]["id"] == "implemented.suite", refused
    assert any("tests/test_guard.py::test_x_is_one changed" in e for e in refused["errors"]), refused["errors"]


# --- Maven: a dependency update ------------------------------------------------------------------


class Bump(MavenDriver):
    """A `preserves` task that moves the build to another version from the local repository."""

    def paths(self, task: Task) -> list[str]:
        return ["pom.xml"]

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        pom = self.root / "pom.xml"
        text = pom.read_text(encoding="utf-8")
        assert "<version>5.12.2</version>" in text
        pom.write_text(text.replace("<version>5.12.2</version>", "<version>5.11.4</version>"), encoding="utf-8")


@pytest.mark.maven
@needs_maven
def test_a_dependency_update_on_maven_is_a_preserves_task(tmp_path: Path, maven_turn):
    root = maven_product(tmp_path / "p")
    plan = Plan("CHG-984", intent="maintenance", spec_change=False, claim_kind="constraint",
                tasks=[Task("TASK-001", "", delta="preserves")])
    driver = Bump(root, plan)
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archived(root, "CHG-984")
    assert driver.halts == [] and set(driver.done_exits) == {0}, driver.done_exits
    _no_red_or_green(archived)
    suites = _suites(archived)
    assert sorted(s["role"] for s in suites) == ["baseline", "run"]
    assert all(s["result"] == "passed" and "demo.BaseTest::base" in s["tests"]["passed"] for s in suites), suites
    assert "<version>5.11.4</version>" in (root / "pom.xml").read_text(encoding="utf-8")
    assert [r["act"]["gate"] for r in records(archived) if r["kind"] == "gate"][-1] == "converged"
