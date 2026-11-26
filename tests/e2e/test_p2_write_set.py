"""3.4 П2 e2e: a Worker that follows `next`/`done`, a Python product under `leash: enforce` with the hook,
judged by write sets and the result of the diff (section 12 of the project).

The Maven variant (B-14) runs on П3's kit: tests/e2e/test_p2_write_set_maven.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

from tests.fixtures.lifecycle_driver import REPO_ROOT, Driver, Plan, git, product
from tests.fixtures.lifecycle_driver import archived as archived_change

CHANGE = "CHG-301-p2"
ACCEPT = {"spec": [f"accept-spec:{CHANGE}"]}


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "src"), str(REPO_ROOT)])
    env["DELTAFUSE_PYTHON"] = Path(sys.executable).as_posix()
    env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "w"
    env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "w@x"
    env.pop("DELTAFUSE_LEASH_INDEX", None)
    return env


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=_env())


def hooked(root: Path, label: str) -> subprocess.CompletedProcess:
    run_git(root, "add", "-A")
    return run_git(root, "commit", "-q", "--allow-empty", "-m", label)


def enforced(root: Path, **workflow) -> Path:
    """The kit product (core/lifecycle_driver.product) under `leash: enforce` with the hook installed,
    the setting committed on `main`, and a Change branch checked out."""
    from deltafuse.core.installer import install

    product(root)
    cfg = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["workflow"].update({"leash": "enforce", **workflow})
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    install(target_dir=root, framework_root=REPO_ROOT)  # the hook, now that the mode is enforce
    assert (root / ".git" / "hooks" / "pre-commit").is_file()
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "the human: enforce")
    git(root, "checkout", "-q", "-b", "change")
    return root


class Uncommitted(Driver):
    """A Worker that commits nothing until the end (owner's decision 1 of the leash model)."""

    def commit(self, label: str) -> None:
        return None


class Hooked(Driver):
    """A Worker that commits after every `done`, through the pre-commit hook."""

    def commit(self, label: str) -> None:
        proc = hooked(self.root, label)
        assert proc.returncode == 0, f"{label}: the hook refused\n{proc.stdout}\n{proc.stderr}"


def _leash(root: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, "-m", "deltafuse", "leash", str(root), *args], cwd=root,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", env=_env())
    return proc.returncode, proc.stdout + proc.stderr


def _archived(root: Path) -> bool:
    return any(p.read_text(encoding="utf-8").find(f"title: {CHANGE}") >= 0
               for p in (root / "docs" / "archive" / "changes").glob("*/change.yaml"))


def test_a_whole_change_without_commits_then_one_commit_through_the_hook(tmp_path: Path):
    root = enforced(tmp_path / "p")
    driver = Uncommitted(root, Plan(CHANGE, answers=ACCEPT))
    final = driver.run()
    assert final["halt"]["kind"] == "done" and _archived(root), final
    assert set(driver.done_exits) == {0}, driver.done_exits
    proc = hooked(root, "the whole Change")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, out = _leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0, out


def test_a_commit_through_the_hook_at_every_gate_then_a_squash_into_main(tmp_path: Path):
    root = enforced(tmp_path / "p")
    driver = Hooked(root, Plan(CHANGE, answers=ACCEPT))
    final = driver.run()
    assert final["halt"]["kind"] == "done" and _archived(root), final
    before = run_git(root, "rev-parse", "main").stdout.strip()
    git(root, "checkout", "-q", "main")
    git(root, "merge", "--squash", "change")
    git(root, "commit", "-q", "--no-verify", "-m", "squash the Change")
    code, out = _leash(root, "--base", before, "--head", "HEAD")  # CI on the push's range
    assert code == 0, out


class HumanMidImplement(Hooked):
    """In the middle of Implement the human commits a README line of their own."""

    seen: list[str] = []

    def act(self, data):
        req = (data.get("requirement") or {}).get("id")
        if req == "implemented.green" and not self.seen:
            root = self.root
            (root / "README.md").write_text("# Kit\n\nThe human's line.\n", encoding="utf-8")
            run_git(root, "add", "README.md")
            refused = run_git(root, "commit", "-q", "-m", "readme")
            self.seen.append(refused.stdout + refused.stderr)
            assert refused.returncode != 0 and "--allow README.md" in self.seen[-1], self.seen[-1]
            code, out = self.cli("decide", root, "--allow", "README.md", "--note", "a line of the human's")
            assert code == 0, out
            run_git(root, "add", "-f", ".deltafuse/receipts")
            proc = run_git(root, "commit", "-q", "-m", "readme, allowed")
            assert proc.returncode == 0, proc.stdout + proc.stderr
            assert run_git(root, "revert", "--no-edit", "HEAD").returncode == 0
        return super().act(data)


def test_a_human_readme_line_mid_implement_with_an_allowance_and_a_revert(tmp_path: Path):
    root = enforced(tmp_path / "p")
    driver = HumanMidImplement(root, Plan(CHANGE, answers=ACCEPT))
    driver.seen = []
    final = driver.run()
    assert driver.seen and final["halt"]["kind"] == "done" and _archived(root), final
    assert set(driver.done_exits) == {0}, driver.done_exits
    code, out = _leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0, out


def test_the_plan_gate_rejected_with_a_note_then_accepted(tmp_path: Path):
    root = enforced(tmp_path / "p", human_gates=["spec", "plan"])
    change_id = CHANGE
    plan = Plan(change_id, answers={
        "plan": ["return-decompose", f"accept-plan:{change_id}"],
        "spec": [f"accept-spec:{change_id}"],
    })
    driver = Hooked(root, plan)
    final = driver.run()
    assert final["halt"]["kind"] == "done" and _archived(root), final
    kinds = [h["kind"] for h in driver.halts]
    assert kinds.count("plan") == 2, driver.halts
    from deltafuse.core import receipts

    archive = archived_change(root, change_id)
    rows = receipts.records(archive)
    verdicts = [r["act"] for r in rows if r["kind"] == "decide" and r["act"].get("subject") == "plan"]
    assert [v["decision"] for v in verdicts] == ["returned", "accepted"]
    assert verdicts[0]["void_from"] == "decomposed" and verdicts[0]["note"] == "what to change"
    decomposed = [r for r in rows if r["kind"] == "gate" and r["act"]["gate"] == "decomposed"]
    assert len(decomposed) == 1 and decomposed[0]["act"]["write_set"]["digest"] == verdicts[1]["write_set_digest"]


def test_a_product_without_git_is_phased_and_not_scoped(tmp_path: Path):
    from deltafuse.core.installer import install

    root = tmp_path / "p"
    product(root)
    cfg = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["workflow"]["leash"] = "enforce"
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    install(target_dir=root, framework_root=REPO_ROOT)
    import shutil

    shutil.rmtree(root / ".git", onerror=lambda f, p, _e: (os.chmod(p, 0o700), f(p)))
    driver = Uncommitted(root, Plan(CHANGE, answers=ACCEPT))
    final = driver.run()
    assert final["halt"]["kind"] == "done" and _archived(root), final
    from deltafuse.core import receipts

    archive = archived_change(root, CHANGE)
    gates = [r for r in receipts.records(archive) if r["kind"] == "gate"]
    assert gates and all(r["act"]["leash"]["checked"] is False for r in gates), [r["act"].get("leash") for r in gates]


def test_a_humans_gitignore_line_with_an_allowance(tmp_path: Path):
    """s4 of the project: the human adds a line to `.gitignore` - the hook names the allowance, and the
    commit with it passes, without `--no-verify`."""
    root = enforced(tmp_path / "p")
    gitignore = root / ".gitignore"
    gitignore.write_text(gitignore.read_text(encoding="utf-8") + "build/\n", encoding="utf-8")
    refused = hooked(root, "ignore build/")
    assert refused.returncode != 0 and "--allow .gitignore" in refused.stdout + refused.stderr
    proc = subprocess.run([sys.executable, "-m", "deltafuse", "decide", str(root), "--allow", ".gitignore",
                           "--note", "build output"], cwd=root, capture_output=True, text=True, env=_env())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    run_git(root, "add", "-f", ".deltafuse/receipts")
    assert hooked(root, "ignore build/, allowed").returncode == 0
    code, out = _leash(root, "--base", "main", "--head", "HEAD")
    assert code == 0, out
