"""3.4 П2, step 4: the scope - the result of a diff against the write sets of the Changes in it.

The walk (tests/fixtures/leash_walk.py) leaves CHG-701 converged and archived, every stage committed
on `main`. Moving `main` back to the first commit makes the walk a Change branch: everything it did is
the range a pull request would show.
"""

from __future__ import annotations

from pathlib import Path

from deltafuse.core.leash import ActiveChange, check_paths, judged_base
from deltafuse.core.writeset import initial
from tests.fixtures.leash_walk import CHANGE, commit, git, leash, product_at, put, walk  # noqa: F401


def _first(root: Path) -> str:
    return git(root, "rev-list", "--max-parents=0", "HEAD").stdout.split()[0]


def _branch(root: Path) -> str:
    """Make the walk a branch `feature` off `main` at the first commit; return that commit."""
    first = _first(root)
    git(root, "checkout", "-q", "-b", "feature")
    git(root, "branch", "-f", "main", first)
    return first


def test_a_whole_change_on_a_branch_is_in_its_write_set(product_at):
    root, _ = product_at("converged")
    first = _branch(root)
    assert judged_base(root) == (first, None)
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0 and payload["violations"] == [], payload
    assert "src/app.py" in payload["paths"] and payload["changes"] == ["CHG-701-writer-walk"]
    code, payload = leash(root)  # the working tree against the merge-base with main
    assert code == 0 and payload["base"] == first, payload


def test_a_commit_outside_every_set_and_its_revert_leave_nothing(product_at):
    """A-6 / О6: judged commit by commit, the revert never undid the verdict on the commit."""
    root, _ = product_at("converged")
    _branch(root)
    put(root, "README.md", "# Product\n\nhuman edit\n")
    commit(root, "readme")  # --no-verify
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 1 and any("README.md" in v and "--allow README.md" in v for v in payload["violations"])
    git(root, "revert", "--no-edit", "HEAD")
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0 and "README.md" not in payload["paths"], payload
    assert leash(root)[0] == 0


def test_a_squash_and_a_change_in_one_commit(product_at):
    """B-2: the Change's set is in its journal, and the journal is in any of these results."""
    root, _ = product_at("converged")
    first = _branch(root)
    git(root, "checkout", "-q", "main")
    git(root, "merge", "--squash", "feature")
    git(root, "commit", "-q", "-m", "squash", "--no-verify")
    code, payload = leash(root, "--base", first, "--head", "HEAD")
    assert code == 0 and payload["violations"] == [], payload


def test_stash_and_pop(product_at):
    root, change = product_at("declared")
    _branch(root)
    put(root, "src/app.py", "BANNER = 'hello'\n")
    git(root, "stash", "-u")
    git(root, "stash", "pop")
    code, payload = leash(root)
    assert code == 0, payload["violations"]


def test_a_rebase_onto_a_newer_main(product_at):
    root, _ = product_at("converged")
    _branch(root)
    git(root, "checkout", "-q", "main")
    put(root, "docs/intake/note.md", "a note\n")
    commit(root, "main moves on")
    git(root, "checkout", "-q", "feature")
    git(root, "rebase", "-q", "main")
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0, payload


def test_main_merged_into_the_branch_brings_nothing_to_judge(product_at):
    root, _ = product_at("converged")
    _branch(root)
    git(root, "checkout", "-q", "main")
    put(root, "src/existing.py", "X = 2  # someone else's change\n")
    commit(root, "hotfix on main")
    git(root, "checkout", "-q", "feature")
    git(root, "merge", "-q", "--no-edit", "--no-verify", "main")
    code, payload = leash(root)
    assert code == 0 and "src/existing.py" not in payload["paths"], payload
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0 and "src/existing.py" not in payload["paths"], payload


def test_during_a_merge_the_newest_merge_base_is_judged(product_at):
    root, _ = product_at("converged")
    _branch(root)
    git(root, "checkout", "-q", "main")
    put(root, "src/existing.py", "X = 2\n")
    commit(root, "main edits a file")
    tip = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "feature")
    put(root, "src/existing.py", "X = 3\n")
    commit(root, "the branch edits it too")
    assert git(root, "merge", "--no-edit", "main", check=False).returncode != 0  # a conflict
    assert judged_base(root)[0] == tip


def test_code_committed_without_its_change_is_refused(product_at):
    root, change = product_at("decomposed")
    put(root, "tests/test_banner.py", "assert True\n")
    git(root, "add", "tests/test_banner.py")
    refused = git(root, "commit", "-q", "-m", "test only", check=False)
    text = refused.stdout + refused.stderr
    assert refused.returncode != 0 and "commit the Change's directory together with its code" in text, text


def test_untracked_files_are_not_in_a_committed_range(product_at):
    root, _ = product_at("converged")
    _branch(root)
    put(root, "src/stray.py", "x = 1\n")
    code, payload = leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0 and "src/stray.py" not in payload["paths"], payload
    code, payload = leash(root)
    assert code == 1 and any("src/stray.py" in v for v in payload["violations"])


def test_two_changes_cover_each_others_files_by_their_sets(tmp_path: Path):
    root = tmp_path
    (root / ".deltafuse").mkdir()
    (root / ".deltafuse" / "config.yaml").write_text("schema_version: 3\nworkflow: {}\n", encoding="utf-8")
    a = {**initial(), "initial": False, "paths": ["src/alpha.py"], "spec": []}
    b = {**initial(), "initial": False, "paths": ["src/beta.py"], "spec": []}
    active = [ActiveChange("CHG-002", "docs/changes/CHG-002", ("docs/changes/CHG-002",), a),
              ActiveChange("CHG-003", "docs/changes/CHG-003", ("docs/changes/CHG-003",), b)]
    errors = check_paths(["src/alpha.py", "src/beta.py", "src/gamma.py", "docs/changes/CHG-003/request.md"],
                         product_root=root, base=None, head=None, active=active, baseline="accepted")
    assert len(errors) == 1 and "src/gamma.py" in errors[0]
