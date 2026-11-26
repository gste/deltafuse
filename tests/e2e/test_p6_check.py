"""E2E of 3.4 П6: what a closed Change pins stays after a merge - `deltafuse check`.

Two Changes are closed on two branches by the lifecycle driver and merged into `main`
(tests/fixtures/check_kit.py, П6's probe). Each scenario is one the merge leaves green today:
`next` says `done`, the leash is `ok`.

- s1: B's code breaks A's frozen test; only a run of the whole suite sees it.
- one id on two branches: an archived Change and a live one carry the same id; the index of Changes by id
  keeps one of them.
- s2: both Changes modify `REQ-01` on different lines; git merges them clean and the text on disk is one
  nobody accepted. s3: the same line; the human resolves the conflict with B's text and A's accepted text is
  gone.
- a frozen test edited by hand.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from deltafuse.core import receipts
from tests.fixtures.check_kit import (
    CORE_MD,
    ProbeDriver,
    a_frozen_test,
    base,
    check,
    cli,
    edit,
    merge,
    rules,
    run_branch,
)
from tests.fixtures.lifecycle_driver import Plan, Task, git


def _accept(change: str) -> dict[str, list[str]]:
    return {"spec": [f"accept-spec:{change}"]}


@dataclass
class Merged:
    """A product with two Changes merged: its root and the ids the Core gave A and B."""

    root: Path
    a: str
    b: str


@pytest.fixture(scope="module")
def s1(tmp_path_factory) -> Merged:
    """A (`system.alpha`) freezes a test that needs `RATE = 1`; B (`system.core`) sets `RATE = 2`."""
    root = tmp_path_factory.mktemp("s1") / "p"
    base(root)
    plan_a = Plan("CHG-001", tasks=[Task("TASK-001", "ALPHA = True", capability="system.alpha",
                                         ref="docs/spec/alpha.md#REQ-02", file="src/alpha.py")],
                  before={"declared.red": a_frozen_test}, answers=_accept("CHG-001"))
    a = ProbeDriver(root, plan_a)
    run_branch(root, "a", a)
    plan_b = Plan("CHG-002", tasks=[Task("TASK-001", "RATE = 2", capability="system.core",
                                         ref="docs/spec/core.md#REQ-02", file="src/config.py")],
                  answers=_accept("CHG-002"))
    b = ProbeDriver(root, plan_b, rewrite=("RATE = 1", "RATE = 2"), tag="b")
    run_branch(root, "b", b)
    merge(root, "a", "b")
    return Merged(root, a.change_id, b.change_id)


def _spec_product(tmp_path_factory, name: str, *, same_line: bool) -> Merged:
    root = tmp_path_factory.mktemp(name) / "p"
    base(root, core_md=CORE_MD)
    plan_a = Plan("CHG-002", tasks=[Task("TASK-001", "FEE2 = True", ref="docs/spec/core.md#REQ-01",
                                         file="src/calc.py")], answers=_accept("CHG-002"))
    a = ProbeDriver(root, plan_a, spec_edit=edit("rate is 1 percent", "rate is 2 percent"))
    run_branch(root, "a", a)
    old, new = ("rate is 1 percent", "rate is 3 percent") if same_line else ("rounded down", "rounded half up")
    plan_b = Plan("CHG-003", tasks=[Task("TASK-001", "RATE = 2", ref="docs/spec/core.md#REQ-01",
                                         file="src/config.py")], answers=_accept("CHG-003"))
    b = ProbeDriver(root, plan_b, spec_edit=edit(old, new), tag="b")
    run_branch(root, "b", b)
    merge(root, "a", "b", theirs=["docs/spec/core.md"])
    return Merged(root, a.change_id, b.change_id)


@pytest.fixture(scope="module")
def s2(tmp_path_factory) -> Merged:
    return _spec_product(tmp_path_factory, "s2", same_line=False)


@pytest.fixture(scope="module")
def s3(tmp_path_factory) -> Merged:
    return _spec_product(tmp_path_factory, "s3", same_line=True)


def _copy(root: Path, tmp_path: Path) -> Path:
    target = tmp_path / "p"
    shutil.copytree(root, target)
    return target


def _commit(root: Path, label: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", label)


def _finding(data: dict[str, Any], rule: str, **match: Any) -> dict[str, Any]:
    found = [f for f in data.get("findings") or [] if f.get("rule") == rule
             and all(f.get(k) == v for k, v in match.items())]
    assert found, data
    return found[0]


def _one_id_on_two_branches(s1: Merged, tmp_path: Path) -> Path:
    """On a branch from the base, a live Change with the id of A, which `main` holds archived (the Core draws an
    id again in one tree; on two branches the same id comes one time in 65 536 for one day and one title)."""
    from deltafuse.core.scaffold import scaffold_change

    root = _copy(s1.root, tmp_path)
    git(root, "checkout", "-q", "-b", "c", "base")
    scaffold_change(root, s1.a, title="The same id")
    _commit(root, "c: the id of A again")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "--no-edit", "c")
    return root


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 5: no `deltafuse check` runs the whole suite after a merge")
def test_s1_b_code_breaks_a_frozen_test(s1: Merged):
    code, data = check(s1.root, "--ci")
    assert code == 1, data
    found = _finding(data, "frozen-failed", change=s1.a, task="TASK-001")
    assert found["test"].endswith("test_alpha_fee"), found
    assert "docs/spec/alpha.md#REQ-02" in found["requirements"], found


def test_change_dirs_keeps_both_directories_of_one_id(s1: Merged, tmp_path: Path):
    root = _one_id_on_two_branches(s1, tmp_path)
    found = [d.relative_to(root).as_posix() for cid, d in receipts.change_dirs(root) if cid == s1.a]
    assert found == [f"docs/changes/{s1.a}", f"docs/archive/changes/{s1.a}"], found


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 4: no `deltafuse check` finds one id on two Changes")
def test_one_id_on_two_branches_is_a_finding(s1: Merged, tmp_path: Path):
    root = _one_id_on_two_branches(s1, tmp_path)
    code, data = check(root, "--ci")
    assert code == 1, data
    found = _finding(data, "id-duplicate", change=s1.a)
    assert len(found.get("dirs") or []) == 2, found


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 4: no `deltafuse check` sees a section merged from two edits")
def test_s2_a_section_merged_from_two_accepted_edits(s2: Merged):
    text = (s2.root / "docs" / "spec" / "core.md").read_text(encoding="utf-8")
    assert "2 percent" in text and "rounded half up" in text  # git merged both clean
    code, data = check(s2.root, "--ci")
    assert code == 1, data
    found = _finding(data, "section", section="docs/spec/core.md#REQ-01")
    assert sorted(h["by"] for h in found["heads"]) == sorted([s2.a, s2.b]), found


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 4: no `deltafuse check`; the human's allowance is not an act")
def test_s2_the_human_accepts_the_merged_text_by_an_allowance(s2: Merged, tmp_path: Path):
    root = _copy(s2.root, tmp_path)
    code, out = cli(root, "decide", root, "--allow", "docs/spec/core.md", "--note", "both edits stand")
    assert code == 0, out
    _commit(root, "human: the merged text")
    code, data = check(root, "--ci")
    assert code == 0, data
    assert rules(data) == [], data


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 4: no `deltafuse check` sees an accepted text lost in a conflict")
def test_s3_the_conflict_resolved_with_b_text_loses_a_text(s3: Merged):
    text = (s3.root / "docs" / "spec" / "core.md").read_text(encoding="utf-8")
    assert "3 percent" in text and "2 percent" not in text
    code, data = check(s3.root, "--ci")
    assert code == 1, data
    found = _finding(data, "section", section="docs/spec/core.md#REQ-01")
    assert sorted(h["by"] for h in found["heads"]) == sorted([s3.a, s3.b]), found


@pytest.mark.xfail(strict=True, reason="3.4 П6 step 4: no `deltafuse check` sees a frozen test edited by hand")
def test_a_frozen_test_edited_by_hand_until_the_human_allows_it(s1: Merged, tmp_path: Path):
    root = _copy(s1.root, tmp_path)
    path = root / "tests" / "test_a_task_001.py"
    path.write_text(path.read_text(encoding="utf-8").replace("'RATE = 1'", "'RATE = 2'"), encoding="utf-8")
    _commit(root, "edit A's test by hand")
    code, data = check(root, "--ci")
    assert code == 1, data
    _finding(data, "frozen-moved", change=s1.a, task="TASK-001")
    code, out = cli(root, "decide", root, "--allow", "tests/test_a_task_001.py", "--note", "the rate is 2 now")
    assert code == 0, out
    _commit(root, "human: allow the test")
    code, data = check(root, "--ci")
    assert code == 0 and rules(data) == [], data
