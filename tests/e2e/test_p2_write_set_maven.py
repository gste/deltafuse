"""3.4 П2 e2e on Maven (B-14): a Worker on `next`/`done` with a JUnit 5 product under `leash: enforce`,
judged by write sets and the result of the diff - on П3's kit (tests/fixtures/maven_kit.py).

The leash model's owner's decision 1: a Change is run whole without commits and committed at the end;
commits mid-Change and a squash change no verdict. The Core runs every test (П3); the write sets judge
what changed (П2). Skipped without Maven, a JDK or the kit's plugins offline.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tests.e2e.test_p2_write_set import _leash, hooked, run_git
from tests.fixtures.evidence_kit import maven_turn, write  # noqa: F401 - a fixture
from tests.fixtures.lifecycle_driver import REPO_ROOT, Plan, Task, git
from tests.fixtures.maven_kit import MavenDriver, maven_product, needs_maven
from tests.fixtures.lifecycle_driver import archived as archived_change

pytestmark = [pytest.mark.maven, needs_maven]

STRAY = "src/main/java/demo/Extra.java"


def _plan(change: str, tasks: list[Task]) -> Plan:
    return Plan(change, tasks=tasks, answers={"spec": [f"accept-spec:{change}"]})


def enforced_maven(root: Path) -> Path:
    """The kit's Maven product under `leash: enforce` with the hook, the setting committed on `main`, and
    a Change branch checked out."""
    from deltafuse.core.installer import install

    maven_product(root)
    cfg = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["workflow"]["leash"] = "enforce"
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    install(target_dir=root, framework_root=REPO_ROOT)  # the hook, now that the mode is enforce
    assert (root / ".git" / "hooks" / "pre-commit").is_file()
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "the human: enforce")
    git(root, "checkout", "-q", "-b", "change")
    return root


class Uncommitted(MavenDriver):
    """Commits nothing until the end."""

    def commit(self, label: str) -> None:
        return None


class Hooked(MavenDriver):
    """Commits after every `done`, through the pre-commit hook."""

    def commit(self, label: str) -> None:
        proc = hooked(self.root, label)
        assert proc.returncode == 0, f"{label}: the hook refused\n{proc.stdout}\n{proc.stderr}"


class StrayFile(Uncommitted):
    """Implement also writes a Java file no task names: the gate's scope refuses it, then it is removed."""

    refused: list[tuple[int, dict]]

    def act(self, data):
        extra = super().act(data)
        if (data.get("requirement") or {}).get("id") == "implemented.green" and not self.refused:
            write(self.root / STRAY, "package demo;\nclass Extra { int x() { return 1; } }\n")
        return extra

    def done(self, *extra: str):
        stray = self.root / STRAY
        if stray.is_file():
            self.refused.append(super().done(*extra))
            stray.unlink()
        return super().done(*extra)


def _archived(root: Path, change: str) -> Path:
    return archived_change(root, change)


def _write_set(archive: Path) -> dict:
    from deltafuse.core import receipts

    [row] = [r for r in receipts.records(archive) if r["kind"] == "gate" and r["act"]["gate"] == "decomposed"]
    return row["act"]["write_set"]


def test_one_maven_task_without_commits_then_one_commit_through_the_hook(tmp_path: Path, maven_turn):
    root = enforced_maven(tmp_path / "p")
    driver = Uncommitted(root, _plan("CHG-980", [Task("TASK-001", "")]))
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    assert set(driver.done_exits) == {0}, driver.done_exits
    archive = _archived(root, "CHG-980")
    ws = _write_set(archive)
    assert ws["paths"] == ["src/main/java/demo/Calc.java", "src/test/java/demo/T001Test.java"], ws
    # The Core's suite records are its own writes in every step, never judged as the Worker's.
    roles = sorted(yaml.safe_load(p.read_text(encoding="utf-8"))["role"]
                   for p in (archive / "evidence" / "suite").glob("*.yaml"))
    assert roles == ["baseline", "run"], roles
    proc = hooked(root, "the whole Change")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, out = _leash(root, "--base", "main", "--head", "HEAD")  # CI on the Change's range
    assert code == 0, out


def test_several_maven_tasks_a_commit_at_every_gate_then_a_squash_into_main(tmp_path: Path, maven_turn):
    root = enforced_maven(tmp_path / "p")
    driver = Hooked(root, _plan("CHG-981", [Task("TASK-001", ""), Task("TASK-002", "")]))
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    assert set(driver.done_exits) == {0}, driver.done_exits
    ws = _write_set(_archived(root, "CHG-981"))
    assert ws["paths"] == ["src/main/java/demo/Calc.java", "src/test/java/demo/T001Test.java",
                           "src/test/java/demo/T002Test.java"], ws
    before = run_git(root, "rev-parse", "main").stdout.strip()
    git(root, "checkout", "-q", "main")
    git(root, "merge", "--squash", "change")
    git(root, "commit", "-q", "--no-verify", "-m", "squash the Change")
    code, out = _leash(root, "--base", before, "--head", "HEAD")  # CI on the push's range
    assert code == 0, out


def test_a_java_file_outside_every_write_set_is_refused_at_the_gate(tmp_path: Path, maven_turn):
    root = enforced_maven(tmp_path / "p")
    driver = StrayFile(root, _plan("CHG-982", [Task("TASK-001", "")]))
    driver.refused = []
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    [(code, data)] = driver.refused
    said = json.dumps(data)
    assert code != 0 and STRAY in said and "write set" in said, data
    proc = hooked(root, "the whole Change")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, out = _leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0, out
