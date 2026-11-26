"""Two Changes closed on two branches and merged (3.4 П6): the kit of `deltafuse check`'s scenarios.

The lifecycle driver walks each Change from `new` to the archive on its own branch; the hooks of
П6's probe: a test file of its own per branch, an edit of a specification section instead of an
appended `REQ`, and an Implement that rewrites a line. Then the branches are merged into `main`.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import yaml

from deltafuse.cli import main
from tests.fixtures.lifecycle_driver import Driver, Plan, Task, git, product

CORE_MD = ("# Core\n\n## REQ-01\n\nThe system MUST calculate a fee.\n\n"
           "- The fee rate is 1 percent.\n- The fee applies to transfers.\n- The fee has no minimum.\n"
           "- Fees are rounded down.\n")


class ProbeDriver(Driver):
    """The driver with a test file per branch (`tag`), a spec edit instead of an appended REQ, and an
    Implement that rewrites a line."""

    def __init__(self, root: Path, plan: Plan, *, spec_edit: Callable[[Path], None] | None = None,
                 rewrite: tuple[str, str] | None = None, tag: str = "a") -> None:
        super().__init__(root, plan)
        self.spec_edit, self.rewrite, self.tag = spec_edit, rewrite, tag

    def test_path(self, task: Task) -> str:
        return f"tests/test_{self.tag}_{task.tid.lower().replace('-', '_')}.py"

    def implement(self, task: Task, *, correctly: bool = True) -> None:
        if self.rewrite and correctly:
            target = self.root / task.file
            old, new = self.rewrite
            target.write_text(target.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
            return
        super().implement(task, correctly=correctly)

    def act(self, data: dict[str, Any]) -> list[str]:
        rid = (data.get("requirement") or {}).get("id")
        if rid == "specified.slice" and self.spec_edit:
            self.spec_passes += 1
            self.spec_edit(self.root)
            self.write_form(data, [], ["Changes the requirement."])
            return []
        return super().act(data)


def sh(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=h", "-c", "user.email=h@x", *args],
                          cwd=root, capture_output=True, text=True)


def base(root: Path, *, core_md: str = CORE_MD) -> str:
    """The kit with two capabilities: `system.core` (core.md; src/calc.py, src/config.py `RATE = 1`) and
    `system.alpha` (alpha.md; src/alpha.py); committed on `main`. Returns the base commit."""
    product(root)
    cat = root / "docs" / "spec" / "_capabilities.yaml"
    data = yaml.safe_load(cat.read_text(encoding="utf-8"))
    caps = data["domains"]["system"]["capabilities"]
    caps["core"]["code_roots"] = ["src/calc.py", "src/config.py"]
    caps["alpha"] = {"summary": "Alpha", "spec": ["docs/spec/alpha.md"], "code_roots": ["src/alpha.py"]}
    cat.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "docs" / "spec" / "alpha.md").write_text("# Alpha\n\n## REQ-01\n\nThe system MUST have alpha.\n",
                                                    encoding="utf-8")
    (root / "docs" / "spec" / "core.md").write_text(core_md, encoding="utf-8")
    (root / "src" / "config.py").write_text("RATE = 1\n", encoding="utf-8")
    (root / "src" / "alpha.py").write_text("A = 0\n", encoding="utf-8")
    gi = root / ".gitignore"
    gi.write_text(gi.read_text(encoding="utf-8") + "__pycache__/\n*.pyc\n.pytest_cache/\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "base: alpha capability, config.py")
    git(root, "tag", "base")
    return sh(root, "rev-parse", "HEAD").stdout.strip()


def run_branch(root: Path, branch: str, driver: Driver) -> dict[str, Any]:
    """One Change from `new` to the archive on a new branch from `main`."""
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-q", "-b", branch)
    final = driver.run()
    assert (final.get("halt") or {}).get("kind") == "done", final
    assert all(code in (0, 1) for code in driver.done_exits), driver.done_exits
    return final


def merge(root: Path, *branches: str, theirs: list[str] = ()) -> None:
    """Merge each branch into `main` (the first fast-forward, the rest with a merge commit); a conflict on the
    paths in *theirs* is resolved by taking the branch's text, as a human would."""
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--ff-only", branches[0])
    for branch in branches[1:]:
        done = sh(root, "merge", "--no-ff", "--no-edit", branch)
        if done.returncode != 0:
            assert theirs, done.stdout + done.stderr
            for rel in theirs:
                sh(root, "checkout", "--theirs", rel)
            git(root, "add", "-A")
            git(root, "commit", "-q", "--no-verify", "--no-edit")


def edit(old: str, new: str) -> Callable[[Path], None]:
    def go(root: Path) -> None:
        path = root / "docs" / "spec" / "core.md"
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return go


def a_frozen_test(driver: Driver) -> None:
    """Change A's oracle: alpha needs `RATE = 1` - the line B's code changes."""
    path = driver.root / "tests" / "test_a_task_001.py"
    path.write_text(
        "from pathlib import Path\n\n\ndef test_alpha_fee():\n"
        "    assert 'RATE = 1' in Path('src/config.py').read_text(encoding='utf-8'), 'alpha needs rate 1'\n"
        "    assert 'ALPHA = True' in Path('src/alpha.py').read_text(encoding='utf-8'), 'alpha missing'\n",
        encoding="utf-8")


def cli(root: Path, *argv: Any) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.chdir(root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = main([str(a) for a in argv])
        except SystemExit as ex:
            code = int(ex.code or 0)
    return code, out.getvalue()


def check(root: Path, *extra: Any) -> tuple[int, dict[str, Any]]:
    """`deltafuse check <root> --json` (with *extra*): the exit code and the JSON."""
    code, out = cli(root, "check", root, "--json", *extra)
    start, end = out.find("{\n"), out.rfind("}")
    try:
        return code, json.loads(out[start:end + 1]) if start >= 0 else {"raw": out}
    except ValueError:
        return code, {"raw": out}


def rules(data: dict[str, Any]) -> list[str]:
    return [str(f.get("rule")) for f in data.get("findings") or []]
