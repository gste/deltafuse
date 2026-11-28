"""3.4.1 D2: the commit of a clean `git merge` is judged by the leash.

`init` installed only `pre-commit`; a clean `git merge` runs `pre-merge-commit` instead, so what a merge
brought in was committed unjudged (reproduced on a service, whose GitLab CI runs no leash job). `init`
now installs the same script under both names.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from deltafuse.core.hook import hook_script, hook_warning
from deltafuse.core.installer import install
from tests.fixtures.leash_walk import (  # noqa: F401
    REPO_ROOT, cli, commit, git, put, set_workflow, product_at, walk,
)
from tests.unit.test_adoption_branch_leash import _adoption_branch


def _hooks(root: Path) -> Path:
    return root / ".git" / "hooks"


def _allow(root: Path, rel: str) -> None:
    code, out = cli("decide", root, "--allow", rel, "--note", "the human's merge", "--json", check=False)
    assert code == 0, out
    git(root, "add", "-f", json.loads(out[out.index("{"):])["written"][0])


def test_init_installs_the_leash_as_pre_merge_commit_and_off_removes_it(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q")
    install(target_dir=root, framework_root=REPO_ROOT)  # advisory: the hooks are there
    for name in ("pre-commit", "pre-merge-commit"):
        assert (_hooks(root) / name).read_text(encoding="utf-8") == hook_script(sys.executable), name
    assert hook_warning(root) is None
    set_workflow(root, leash="off")
    install(target_dir=root, force=True, framework_root=REPO_ROOT)
    assert not (_hooks(root) / "pre-commit").exists() and not (_hooks(root) / "pre-merge-commit").exists()


def test_a_foreign_pre_commit_is_left_and_pre_merge_commit_still_installed(tmp_path: Path, capsys):
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q")
    foreign = _hooks(root) / "pre-commit"
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
    install(target_dir=root, framework_root=REPO_ROOT)
    assert foreign.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
    assert "deltafuse leash" in (_hooks(root) / "pre-merge-commit").read_text(encoding="utf-8")
    assert "pre-commit hook DeltaFuse did not write" in capsys.readouterr().err


def test_a_clone_without_the_merge_hook_is_told(tmp_path: Path):
    """A clone installed by 3.4.0 has `pre-commit` only: its merges go unjudged, and the commands say so."""
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q")
    install(target_dir=root, framework_root=REPO_ROOT)
    (_hooks(root) / "pre-merge-commit").unlink()
    warning = hook_warning(root)
    assert warning and "pre-merge-commit hook is not active" in warning and "deltafuse init" in warning, warning
    install(target_dir=root, framework_root=REPO_ROOT)
    assert hook_warning(root) is None


@pytest.mark.parametrize("installer", ["sh", "ps1"])
def test_the_script_installers_install_it_too(tmp_path: Path, installer: str):
    from tests.integration.test_audit2_script_installers import _ps1, _sh

    target = tmp_path / "product"
    target.mkdir()
    git(target, "init", "-q")
    if installer == "sh":
        proc = _sh(target)
    else:
        proc = _ps1(tmp_path, f"& '{REPO_ROOT / 'scripts' / 'init.ps1'}' '{target}'; exit $LASTEXITCODE")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    pre_commit = (_hooks(target) / "pre-commit").read_text(encoding="utf-8")
    assert "deltafuse leash" in pre_commit
    assert (_hooks(target) / "pre-merge-commit").read_text(encoding="utf-8") == pre_commit


def test_a_clean_merge_bringing_code_outside_every_change_is_refused(product_at):
    root, _ = product_at("converged")  # enforce, on `main`
    git(root, "checkout", "-q", "-b", "side")
    put(root, "src/stray.py", "x = 1\n")
    commit(root, "code outside every Change")  # --no-verify
    git(root, "checkout", "-q", "main")
    merged = git(root, "merge", "--no-ff", "--no-edit", "side", check=False)
    text = merged.stdout + merged.stderr
    assert merged.returncode != 0 and "src/stray.py" in text and "write set of no Change" in text, text
    git(root, "merge", "--abort")

    git(root, "checkout", "-q", "side")
    _allow(root, "src/stray.py")
    assert commit(root, "the allowance", verify=True).returncode == 0
    git(root, "checkout", "-q", "main")
    merged = git(root, "merge", "--no-ff", "--no-edit", "side", check=False)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert git(root, "rev-parse", "-q", "--verify", "HEAD^2").returncode == 0  # a merge commit


def test_a_merge_into_an_adoption_branch_is_judged(tmp_path: Path):
    """The services' case: DeltaFuse on `_`, none on `master` and on `rc`; `rc` merged into `_`."""
    root, _ = _adoption_branch(tmp_path)
    git(root, "checkout", "-q", "-b", "rc", "master")
    put(root, "src/rc.py", "RC = 1\n")
    git(root, "add", "src/rc.py")  # not `add -A`: `_`'s ignored scaffold lies in this tree too
    git(root, "commit", "-q", "-m", "people's code")
    git(root, "checkout", "-q", "_")
    merged = git(root, "merge", "--no-ff", "--no-edit", "rc", check=False)
    text = merged.stdout + merged.stderr
    assert merged.returncode != 0 and "src/rc.py" in text, text

    _allow(root, "src/rc.py")  # the merge stopped with its result in the tree
    done = git(root, "commit", "--no-edit", check=False)  # the merge's commit, through pre-commit
    assert done.returncode == 0, done.stdout + done.stderr
    assert git(root, "rev-parse", "-q", "--verify", "HEAD^2").returncode == 0
