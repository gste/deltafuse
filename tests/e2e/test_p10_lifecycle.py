"""3.4 П10 step 11: a Change on the lifecycle driver, its artifacts written only from the forms `next --json`
hands out, from Intake to the archive.

Scenarios the project document lists that П9 and П2 did not drive already: a feature with two capabilities
and three tasks; the gap pass rewriting the routing; the human's allowance of a specification file in the
middle of Implement; the hard switch of an early-3.4 product by `init --force`. Throughout: every
`artifact write` exits 0 (the driver asserts it), no `.deltafuse/journal/` appears, every `write` record's
`act` has its four keys, and the spec verdict carries the difference (`act.delta`).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from deltafuse.core import receipts
from tests.fixtures.lifecycle_driver import Driver, Plan, Task, git, product

WRITE_ACT = ["artifact", "fields", "id", "operation"]


def _archive(root: Path, change: str) -> Path:
    [archived] = (root / "docs" / "archive" / "changes").glob(f"*-{change}")
    return archived


def _model_holds(root: Path, archived: Path) -> list[dict]:
    rows = receipts.records(archived)
    writes = [r for r in rows if r["kind"] == "write"]
    assert writes and all(sorted(r["act"]) == WRITE_ACT for r in writes), [r["act"] for r in writes]
    assert not (root / ".deltafuse" / "journal").exists()
    return rows


def _spec_verdict(rows: list[dict]) -> dict:
    return [r["act"] for r in rows if r["kind"] == "decide" and r["act"].get("subject") == "spec"][-1]


def _two_capabilities(root: Path) -> None:
    catalog = root / "docs" / "spec" / "_capabilities.yaml"
    data = yaml.safe_load(catalog.read_text(encoding="utf-8"))
    data["domains"]["system"]["capabilities"]["extra"] = {
        "summary": "Extra capability", "spec": ["docs/spec/extra.md"], "code_roots": ["src/extra"]}
    data["domains"]["system"]["capabilities"]["core"]["code_roots"] = ["src/calc.py"]
    catalog.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "docs" / "spec" / "extra.md").write_text("# Extra\n\n## REQ-01\n\nThe system MUST extend.\n",
                                                    encoding="utf-8")
    (root / "src" / "extra").mkdir(parents=True, exist_ok=True)
    (root / "src" / "extra" / "ext.py").write_text("Y = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a second capability")


def test_a_feature_with_two_capabilities_and_three_tasks_goes_to_the_archive(tmp_path: Path):
    root = product(tmp_path / "p")
    _two_capabilities(root)
    plan = Plan("CHG-990", tasks=[
        Task("TASK-001", "ADD = True"),
        Task("TASK-002", "MUL = True", depends_on=["TASK-001"]),
        Task("TASK-003", "EXTRA = True", capability="system.extra", ref="docs/spec/extra.md#REQ-02",
             file="src/extra/ext.py"),
    ], answers={"spec": ["accept-spec:CHG-990"]})
    driver = Driver(root, plan)
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archived = _archive(root, "CHG-990")
    rows = _model_holds(root, archived)
    assert set(driver.done_exits) == {0}, driver.done_exits
    assert sorted(p.name for p in (archived / "slices").glob("*.md")) == ["system.core.md", "system.extra.md"]
    routing = yaml.safe_load((archived / "routing.yaml").read_text(encoding="utf-8"))["claims"]
    assert [row["primary_capability"] for row in routing.values()] == ["system.core", "system.core", "system.extra"]
    assert driver.spec_passes == 2  # one Specify per slice
    delta = _spec_verdict(rows)["delta"]
    assert {"docs/spec/core.md#REQ-02", "docs/spec/extra.md#REQ-02"} <= set(delta), delta
    prose = (archived / "spec-delta.md").read_text(encoding="utf-8")
    assert "## system.core" in prose and "## system.extra" in prose


def test_the_gap_pass_writes_the_routing_again(tmp_path: Path):
    """A Verify gap the human reopens for Analyze voids `analyzed`: routing is the Worker's to write again."""
    root = product(tmp_path / "p")
    plan = Plan("CHG-991", outcomes=["spec-gap", "converged"], before={"analyzed.changed": lambda d: (d.change / "verification.md").unlink(missing_ok=True)},
                answers={"spec": ["accept-spec:CHG-991"], "converged.outcome": ["return-analyze"]})
    driver = Driver(root, plan)
    assert driver.run()["halt"]["kind"] == "done"
    _model_holds(root, _archive(root, "CHG-991"))
    # Analyze, then the gap pass: both writes of the routing taken (exit 0, the driver asserts it); the second,
    # the same claims to the same capability, is a no-op of the Writer - no second record.
    writes = [argv for argv in driver.commands if argv[:2] == ["artifact", "write"] and "routing" in argv]
    assert len(writes) == 2, writes
    assert driver.done_exits.count(1) == 1  # the planned stop at the human's gap


def test_the_humans_allowance_of_a_specification_file_mid_implement(tmp_path: Path):
    """In the middle of Implement the human rewords a specification file the Change does not touch and allows
    it: it does not become the Change's difference, the verdict stands, the Change goes to the archive."""
    root = product(tmp_path / "p")
    notes = root / "docs" / "spec" / "notes.md"
    notes.write_text("# Notes\n\nThe calculator is small.\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "notes")

    def human(d: Driver) -> None:
        notes.write_text("# Notes\n\nThe calculator is small and fast.\n", encoding="utf-8")
        code, out = d.cli("decide", d.root, "--allow", "docs/spec/notes.md", "--note", "the human's wording")
        assert code == 0, out
        d.commit("the human's note, allowed")

    plan = Plan("CHG-992", answers={"spec": ["accept-spec:CHG-992"]}, before={"implemented.green": human})
    driver = Driver(root, plan)
    assert driver.run()["halt"]["kind"] == "done"
    assert set(driver.done_exits) == {0}, driver.done_exits
    rows = _model_holds(root, _archive(root, "CHG-992"))
    assert list(_spec_verdict(rows)["delta"]) == ["docs/spec/core.md#REQ-02"]
    [allow] = [r for r in receipts.product_records(root) if r["kind"] == "allow"]
    assert "docs/spec/notes.md" in allow["act"]["anchors"], allow["act"]


def test_init_force_switches_an_early_3_4_product(tmp_path: Path):
    """The hard switch (section 4): a product of 3.4 before П10 - the Writer's transaction journal, skills
    with JSON examples - is refused while a Change is in docs/changes, and switched by `init --force` once
    none is: the journal goes, the skills are the new ones, the .gitignore line stays as it was."""
    from deltafuse.cli import main

    root = product(tmp_path / "p")
    journal = root / ".deltafuse" / "journal"
    journal.mkdir()
    (journal / "tx-1.json").write_text('{"transaction_id": "tx-1", "state": "committed"}', encoding="utf-8")
    skill = root / ".agents" / "skills" / "specify" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + '\n```json\n{"fields": {"added": []}}\n```\n',
                     encoding="utf-8")
    gitignore = root / ".gitignore"
    gitignore.write_text(gitignore.read_text(encoding="utf-8") + ".deltafuse/journal/\n", encoding="utf-8")
    before = gitignore.read_text(encoding="utf-8")
    lock = root / ".deltafuse" / "lock.yaml"  # the pin of the earlier Core
    import re

    lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "cd" * 32, lock.read_text(encoding="utf-8")),
                    encoding="utf-8")
    change = root / "docs" / "changes" / "CHG-001"
    change.mkdir(parents=True)
    (change / "change.yaml").write_text("schema_version: 3\nid: CHG-001\ntitle: Open\n", encoding="utf-8")

    assert main(["init", str(root), "--force"]) != 0  # an active Change: closed first, no translation
    assert journal.is_dir()
    import shutil

    shutil.rmtree(change)
    assert main(["init", str(root), "--force"]) == 0
    assert not journal.exists()
    assert "```json" not in skill.read_text(encoding="utf-8")
    assert gitignore.read_text(encoding="utf-8") == before
