"""3.4.1 D1: a branch that adopts DeltaFuse while the main branch has none is judged.

Three services kept DeltaFuse on a branch of their own while `origin/master` had none. The leash judged
from the merge-base with the main branch (3.4 П2), that commit had no pin, and every commit of the
branch read as the one that installs DeltaFuse: under `enforce` nothing was judged (3.3.14 judged from
HEAD). The branch is now judged from the commit that installed DeltaFuse on it; only that commit is not.
"""

from __future__ import annotations

import json
from pathlib import Path

from deltafuse.core.installer import install
from deltafuse.core.leash import judged_base
from tests.fixtures.leash_walk import REPO_ROOT, cli, commit, git, leash, put, set_workflow


def _head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").stdout.strip()


def _adoption_branch(tmp_path: Path) -> tuple[Path, str]:
    """A service whose `master` has no DeltaFuse, adopting it on the branch `_` under enforce.
    Returns (product root, the install commit), the install committed through the hook."""
    root = tmp_path / "service"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "core.autocrlf", "false")
    put(root, "README.md", "service\n")
    put(root, "src/existing.py", "X = 1\n")
    commit(root, "the service before DeltaFuse")
    git(root, "checkout", "-q", "-b", "_")
    install(target_dir=root, framework_root=REPO_ROOT)
    set_workflow(root, leash="enforce")
    install(target_dir=root, framework_root=REPO_ROOT)  # the hook, now that the mode is enforce
    installed = commit(root, "install DeltaFuse", verify=True)
    assert installed.returncode == 0, installed.stdout + installed.stderr  # the install is not judged
    return root, _head(root)


def test_the_install_commit_is_not_judged_and_the_branch_after_it_is(tmp_path: Path):
    root, install_commit = _adoption_branch(tmp_path)
    code, payload = leash(root, "--base", "master", "--head", "HEAD")
    assert code == 0 and payload["skipped"] is True and "not installed at the base" in payload["note"], payload
    base, note = judged_base(root)
    assert base == install_commit and install_commit[:12] in note, (base, note)

    put(root, "src/stray.py", "x = 1\n")
    code, payload = leash(root)  # the working tree, as `done` judges it
    assert code == 1 and payload["skipped"] is False and payload["base"] == install_commit, payload
    assert any("src/stray.py" in v and "write set of no Change" in v for v in payload["violations"]), payload
    refused = commit(root, "code outside every Change", verify=True)
    text = refused.stdout + refused.stderr
    assert refused.returncode != 0 and "src/stray.py" in text and "write set of no Change" in text, text

    commit(root, "the same, past the hook")  # --no-verify: CI judges the range
    code, payload = leash(root, "--base", "master", "--head", "HEAD")
    assert code == 1 and payload["base"] == install_commit, payload
    assert any("src/stray.py" in v for v in payload["violations"]) and "src/existing.py" not in payload["paths"]
    assert install_commit[:12] in payload["note"], payload


def test_an_allowance_lets_the_path_pass(tmp_path: Path):
    root, _ = _adoption_branch(tmp_path)
    put(root, "src/stray.py", "x = 1\n")
    code, out = cli("decide", root, "--allow", "src/stray.py", "--note", "the human's own code", "--json",
                    check=False)
    assert code == 0, out
    record = json.loads(out[out.index("{"):])["written"][0]
    git(root, "add", "-f", record)
    passed = commit(root, "code with its allowance", verify=True)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    code, payload = leash(root, "--base", "master", "--head", "HEAD")
    assert code == 0 and payload["skipped"] is False and payload["violations"] == [], payload


def test_a_commit_and_its_revert_leave_nothing_on_the_branch(tmp_path: Path):
    """A-6 holds from the install commit as from a merge-base."""
    root, _ = _adoption_branch(tmp_path)
    put(root, "README.md", "service\n\na human's line\n")
    commit(root, "readme")
    assert leash(root, "--base", "master", "--head", "HEAD")[0] == 1
    git(root, "revert", "--no-edit", "HEAD")
    code, payload = leash(root, "--base", "master", "--head", "HEAD")
    assert code == 0 and payload["skipped"] is False and "README.md" not in payload["paths"], payload
    assert leash(root)[0] == 0


def test_a_main_branch_with_deltafuse_is_judged_from_the_merge_base_as_before(tmp_path: Path):
    root, install_commit = _adoption_branch(tmp_path)
    git(root, "checkout", "-q", "master")
    git(root, "merge", "-q", "--ff-only", "_")  # DeltaFuse reaches master
    git(root, "checkout", "-q", "-b", "feature")
    put(root, "docs/intake/note.md", "a note\n")
    commit(root, "a note")
    assert judged_base(root) == (install_commit, None)
    code, payload = leash(root, "--base", "master", "--head", "HEAD")
    assert code == 0 and payload.get("note") is None and payload["base"] == install_commit, payload
