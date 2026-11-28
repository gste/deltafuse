"""3.4 П6 step 3: the human's acts and who saw whom (`over`), not the clock (owner's decision 1).

An accepted verdict on a specification records, per section of its difference, the acts on that section that
stood in the tree when it was written (`act.over`, `check.over_sections`); the head of a section is the act no
act on it saw. The verdicts here are written as `decide --spec` writes them - the difference as the disk holds it,
`over` by the same function - into a Change's journal on a branch; the branches are merged with git.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from deltafuse.core import check, receipts
from deltafuse.core.decide import apply_decision
from deltafuse.core.spec_acceptance import base_sections, sections_now
from tests.fixtures.lifecycle_driver import git, product

REF = "docs/spec/core.md#REQ-01"


def _edit(root: Path, old: str, new: str) -> None:
    path = root / "docs" / "spec" / "core.md"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def _verdict(root: Path, change_id: str, *, archived: bool = True) -> str:
    """A Change whose accepted verdict holds REQ-01 as the disk has it now; its id is the record's digest."""
    home = "docs/archive/changes" if archived else "docs/changes"
    folder = root / home / change_id
    folder.mkdir(parents=True)
    (folder / "change.yaml").write_text(yaml.safe_dump({"schema_version": 3, "id": change_id, "title": change_id,
                                                        "route": "code", "intent": "feature"}), encoding="utf-8")
    act = {"subject": "spec", "decision": "accepted", "delta": {REF: sections_now(root)[REF]},
           check.OVER: check.over_sections(root, [REF], exclude=folder)}
    row = receipts.append(folder, change=change_id, kind="decide", act=act, by="human")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", f"{change_id} accepted")
    return str(row["digest"])


def _heads(root: Path) -> list[str]:
    tree = check.Tree(root)
    return sorted(a.by for a in check.heads(check.section_acts(tree), REF))


def _merge(root: Path, branch: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "user.name=h", "-c", "user.email=h@x", "merge", "--no-ff", "--no-edit",
                           branch], cwd=root, capture_output=True, text=True)


def _base(tmp_path: Path) -> Path:
    root = product(tmp_path / "p")
    (root / "docs" / "spec" / "core.md").write_text(
        "# Core\n\n## REQ-01\n\nThe rate is 1 percent.\n\nIt applies to transfers.\n\nFees are rounded down.\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "base")
    return root


def test_verdicts_one_after_another_leave_one_head(tmp_path: Path):
    root = _base(tmp_path)
    _edit(root, "1 percent", "2 percent")
    first = _verdict(root, "CHG-001")
    _edit(root, "2 percent", "3 percent")
    _verdict(root, "CHG-002")
    assert _heads(root) == ["CHG-002"]
    [second] = [a for a in check.section_acts(check.Tree(root)) if a.by == "CHG-002"]
    assert second.saw(REF) == [first]


def test_main_merged_into_the_branch_before_the_verdict_leaves_one_head(tmp_path: Path):
    """By the clock B's base saw nothing; by `over` B saw A, which came into its branch before its verdict."""
    root = _base(tmp_path)
    git(root, "checkout", "-q", "-b", "b")
    git(root, "checkout", "-q", "main")
    _edit(root, "1 percent", "2 percent")
    _verdict(root, "CHG-001")
    git(root, "checkout", "-q", "b")
    assert _merge(root, "main").returncode == 0
    _edit(root, "rounded down", "rounded half up")
    _verdict(root, "CHG-002")
    git(root, "checkout", "-q", "main")
    assert _merge(root, "b").returncode == 0
    assert _heads(root) == ["CHG-002"]


def test_two_branches_leave_two_heads_and_the_allowance_after_the_merge_one(tmp_path: Path):
    root = _base(tmp_path)
    git(root, "checkout", "-q", "-b", "a")
    _edit(root, "1 percent", "2 percent")
    _verdict(root, "CHG-001")
    git(root, "checkout", "-q", "-b", "b", "main")
    _edit(root, "rounded down", "rounded half up")
    _verdict(root, "CHG-002")
    git(root, "checkout", "-q", "main")
    assert _merge(root, "a").returncode == 0 and _merge(root, "b").returncode == 0
    assert _heads(root) == ["CHG-001", "CHG-002"]  # neither saw the other

    apply_decision(root, allow=["docs/spec/core.md"], note="both edits stand")
    [allow] = [r for r in receipts.product_records(root) if r["kind"] == "allow"]
    assert sorted(allow["act"][check.OVER][REF]) == sorted(
        a.id for a in check.section_acts(check.Tree(root)) if a.by != "allow")
    assert _heads(root) == ["allow"]


def test_the_allowance_that_saw_another_comes_after_it_in_the_same_second(tmp_path: Path, monkeypatch):
    """П10 made a second allowance wait for the next second: allowances were read by their time. Now the one that
    saw the other comes after it (decision 1)."""
    from deltafuse.core.scaffold import scaffold_change

    root = _base(tmp_path)
    change = scaffold_change(root, "CHG-001", title="Open before the allowances")
    monkeypatch.setattr(receipts, "utc_now", lambda: "2099-01-01T00:00:00Z")
    for text in ("2 percent", "3 percent"):
        _edit(root, "1 percent" if text == "2 percent" else "2 percent", text)
        apply_decision(root, allow=["docs/spec/core.md"], note=f"the rate is {text}")
    rows = check.allowances(root)
    assert [r["act"]["note"] for r in rows] == ["the rate is 2 percent", "the rate is 3 percent"]
    assert rows[1]["act"][check.OVER][REF] == [rows[0]["digest"]]
    assert base_sections(change, root)[REF] == sections_now(root)[REF]  # the second one's text is the base


def test_an_allowance_of_a_frozen_test_file_names_the_freezes_it_saw(tmp_path: Path):
    """Decision 6: the human's allowance that saw a freeze replaces it - `over` names it by its Change and task."""
    root = _base(tmp_path)
    folder = root / "docs" / "archive" / "changes" / "CHG-001"
    (folder / "tasks").mkdir(parents=True)
    (folder / "evidence" / "red").mkdir(parents=True)
    (folder / "change.yaml").write_text("schema_version: 3\nid: CHG-001\ntitle: A\nroute: code\nintent: feature\n",
                                        encoding="utf-8")
    (folder / "tasks" / "TASK-001.md").write_text("---\nid: TASK-001\nspec_refs: [docs/spec/core.md#REQ-01]\n---\n",
                                                  encoding="utf-8")
    (folder / "evidence" / "red" / "TASK-001.yaml").write_text(yaml.safe_dump({
        "result": "expected-failure", "tests": {"failed": ["tests.test_base::test_base"]},
        "red_oracle_tests": {"version": 1, "tests": [{"path": "tests/test_base.py", "test": "test_base",
                                                      "body": "x", "context": "y"}], "files": []}}), encoding="utf-8")
    receipts.append(folder, change="CHG-001", kind="gate", act={"gate": "intake"})
    for gate in ("analyzed", "specified", "decomposed", "declared", "implemented", "converged"):
        receipts.append(folder, change="CHG-001", kind="gate", act={"gate": gate})
    apply_decision(root, allow=["tests/test_base.py"], note="the base test changes")
    [allow] = [r for r in receipts.product_records(root) if r["kind"] == "allow"]
    assert allow["act"][check.OVER] == {"tests/test_base.py": ["CHG-001/TASK-001"]}
    tree = check.Tree(root)
    [freeze] = check.freezes(tree)
    assert check.replaced(tree, freeze, "tests/test_base.py")
