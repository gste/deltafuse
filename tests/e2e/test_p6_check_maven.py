"""E2E of 3.4 П6 step 5 on Maven: B's code breaks A's frozen JUnit test; only the whole-suite run of `check` sees it.

The Maven kit of П3 (tests/fixtures/maven_kit.py, `mvn -o`). A freezes `demo.T001Test`, which needs
`Rate.RATE == 1`; B, on another branch, sets it to 2 under its own gates. Both converge, the merge is clean,
and `deltafuse check` names A's test by A's Change and task, with the requirement it delivers. Skipped without
Maven, a JDK or the plugins offline.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixtures.check_kit import check, merge, run_branch
from tests.fixtures.evidence_kit import maven_turn, write  # noqa: F401 - a fixture
from tests.fixtures.lifecycle_driver import Plan, Task, git
from tests.fixtures.maven_kit import MavenDriver, maven_product, needs_maven

pytestmark = [pytest.mark.maven, needs_maven]

RATE = "src/main/java/demo/Rate.java"


def _rate(value: int) -> str:
    return f"package demo;\npublic class Rate {{\n  public static final int RATE = {value};\n}}\n"


class RateDriver(MavenDriver):
    """B: its task sets `Rate.RATE` to 2; its oracle reads it - Calc.java is not touched."""

    def paths(self, task: Task) -> list[str]:
        return [RATE, self.test_path(task)]

    def oracle(self, task: Task) -> str:
        rel = self.test_path(task)
        if not (self.root / rel).is_file():
            write(self.root / rel, "package demo;\nimport org.junit.jupiter.api.Test;\n"
                                   "import static org.junit.jupiter.api.Assertions.*;\n"
                                   f"class {self.test_class(task)} {{\n  @Test void rate() {{ assertEquals(2, Rate.RATE); }}\n}}\n")
        return rel

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        write(self.root / RATE, _rate(2 if correctly else 3))


def test_b_code_breaks_a_frozen_junit_test_after_the_merge(tmp_path: Path, maven_turn):
    root = maven_product(tmp_path / "p")
    write(root / RATE, _rate(1))
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "the rate")
    a = MavenDriver(root, Plan("Alpha", tasks=[Task("TASK-001", "")], answers={"spec": ["accept-spec:Alpha"]}))
    a.oracle_body["TASK-001"] = "assertEquals(7, new Calc().op001()); assertEquals(1, Rate.RATE);"
    run_branch(root, "a", a)
    b = RateDriver(root, Plan("Rate", tasks=[Task("TASK-002", "")], answers={"spec": ["accept-spec:Rate"]}))
    run_branch(root, "b", b)
    merge(root, "a", "b")
    code, data = check(root, "--ci")
    assert code == 1, data
    [found] = [f for f in data["findings"] if f["rule"] == "frozen-failed"]
    assert (found["change"], found["task"], found["test"]) == (a.change_id, "TASK-001", "demo.T001Test::works"), found
    assert found["requirements"] == ["docs/spec/core.md#REQ-02"], found
    assert data["merge"]["brought"] == [b.change_id], data
    assert data["suite"]["failed"] == 1, data
