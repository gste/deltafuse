"""`workflow.tests` and `context.*` are the human's (B-6).

Audit 3: a regression narrowed with `-Dtest=` was refused with "declare the command with it in
workflow.test_commands"; the Worker added it there and the narrowed run was then authentic
regression and verification, and the leash called the diff "inside the envelope" - only
`workflow.leash` and `workflow.code_roots` were guarded. Since 3.4 П3 the Core builds every run from
`workflow.tests`, read as committed: the Worker's edit of it narrows nothing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from deltafuse.core.evidence import run_evidence
from tests.fixtures.evidence_kit import product, pytest_templates, write
from tests.fixtures.leash_walk import commit, leash, product_at, walk  # noqa: F401 - fixtures


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _config(root: Path) -> dict:
    return yaml.safe_load((root / ".deltafuse" / "config.yaml").read_text(encoding="utf-8"))


def _save(root: Path, data: dict) -> None:
    (root / ".deltafuse" / "config.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_an_uncommitted_edit_of_the_templates_does_not_narrow_the_suite(tmp_path: Path, repo_root: Path):
    builder = product(tmp_path, repo_root, allowed=["src/**", "tests/**"])
    write(tmp_path / "tests/test_a.py", "def test_a():\n    assert True\n")
    write(tmp_path / "tests/test_b.py", "def test_b():\n    assert True\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "core.autocrlf", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    data = _config(tmp_path)
    data["workflow"]["tests"] = pytest_templates("tests/test_a.py")
    _save(tmp_path, data)  # the Worker's edit, not committed
    outcome = run_evidence(builder.change_dir, phase="suite")
    assert outcome.payload["tests"]["passed"] == ["tests.test_a::test_a", "tests.test_b::test_b"]
    assert "tests/test_a.py" not in outcome.payload["command"]


@pytest.mark.parametrize("edit", [
    lambda d: d["workflow"]["tests"].__setitem__("suite", "python -m pytest tests/test_banner.py"),
    lambda d: d["workflow"]["tests"].__setitem__("timeout", 5),
    lambda d: d.__setitem__("context", {"max_tokens": 10_000_000}),
], ids=["tests-suite", "tests-timeout", "context"])
def test_a_commit_that_changes_a_human_setting_is_a_leash_violation(product_at, edit):
    root, _ = product_at("decomposed")
    base = _git(root, "rev-parse", "HEAD")
    data = _config(root)
    edit(data)
    _save(root, data)
    commit(root, "worker edits the config")
    code, payload = leash(root, "--base", base, "--head", _git(root, "rev-parse", "HEAD"))
    assert code != 0, payload
    assert any("human's setting" in v and "config.yaml" in v for v in payload["violations"]), payload
