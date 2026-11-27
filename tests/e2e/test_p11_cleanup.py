"""E2E of 3.4 П11: the cleanup of 3.4.

- u6, u7 (П11's probe `probe_launder.py`): an edit of the human's settings lies on the disk before `init --force`;
  the upgrade rewrites `framework.version` in config.yaml, and its `init` record vouches for the bytes of the whole
  file - the edit with them. The hooked commit and the leash in CI pass it without an allowance.
- dead keys: `paths:` in config.yaml, `workflow:` in lock.yaml - nothing reads them.
- one pin check: the Writer asks only whether the lock pins this Core, not whether config agrees with the lock,
  and writes where `next` stops.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from deltafuse.core.installer import install
from tests.fixtures.ids import open_change
from tests.fixtures.leash_walk import REPO_ROOT, cli, commit, git, leash, put, set_workflow, write

OLDER = "0.9.1"


def _older_pin(root: Path) -> None:
    """config.yaml and lock.yaml as an older Core left them: another version, another content hash."""
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    for rel in (".deltafuse/config.yaml", ".deltafuse/lock.yaml"):
        path = root / rel
        text = path.read_text(encoding="utf-8").replace(version, OLDER)
        path.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, text), encoding="utf-8")


def _enforced_product(root: Path, *, config_too: bool = True) -> str:
    """A product under `leash: enforce` with the hook, pinned to an older Core, committed; returns HEAD."""
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    put(root, "src/app.py", "X = 1\n")
    put(root, "pom.xml", "<project/>\n")
    put(root, "README.md", "# p\n")
    install(target_dir=root, framework_root=REPO_ROOT)
    commit(root, "baseline")
    set_workflow(root, leash="enforce", code_roots=["src/**"])
    install(target_dir=root, framework_root=REPO_ROOT)  # the hook
    commit(root, "the human: enforce")
    if config_too:
        _older_pin(root)
    else:
        lock = root / ".deltafuse" / "lock.yaml"
        lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, lock.read_text(encoding="utf-8")),
                        encoding="utf-8")
    commit(root, "setup: an older pin")
    return git(root, "rev-parse", "HEAD").stdout.strip()


@pytest.mark.xfail(strict=True, reason="П11 step 2: the `init` record vouches only for what it saw (`was`)")
@pytest.mark.parametrize("edit", [{"code_roots": ["src/**", "pom.xml"]}, {"leash": "off"}], ids=["u6", "u7"])
def test_an_edit_of_the_human_settings_before_init_force_is_not_laundered(tmp_path: Path, edit: dict):
    root = tmp_path / "p"
    base = _enforced_product(root)
    set_workflow(root, **edit)  # the human's - or a Worker's - edit, not committed
    cli("init", root, "--force")
    proc = commit(root, "upgrade", verify=True)
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0 and "--allow .deltafuse/config.yaml" in out, out
    commit(root, "upgrade, past the hook")
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code != 0 and any(".deltafuse/config.yaml" in v for v in data["violations"]), data


@pytest.mark.xfail(strict=True, reason="П11 step 3: `paths` is a dead key")
def test_paths_in_config_is_an_unknown_key(tmp_path: Path):
    from deltafuse.core.config import validate_config

    install(target_dir=tmp_path, framework_root=REPO_ROOT)
    cfg = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["paths"] = {"intake": "docs/intake", "changes": "docs/changes"}
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert any("unknown top-level keys ['paths']" in e for e in validate_config(tmp_path))


@pytest.mark.xfail(strict=True, reason="П11 step 3: the lock is the pin only")
def test_a_lock_with_a_workflow_section_is_not_a_lock():
    from deltafuse.core.schemas import SchemaRegistry

    lock = {"schema_version": 3,
            "framework": {"version": "9.9.9", "source": "deltafuse://v9.9.9", "content_hash": "sha256:" + "0" * 64},
            "workflow": {"auto_accept_decisions": False}}
    assert SchemaRegistry().validate("lock", lock)


@pytest.mark.xfail(strict=True, reason="П11 step 4: the Writer asks the one pin check")
def test_the_writer_refuses_where_config_and_lock_disagree(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    install(target_dir=root, framework_root=REPO_ROOT)
    change = open_change(root, "CHG-901", title="Pin")
    cfg = root / ".deltafuse" / "config.yaml"
    cfg.write_text(re.sub(r"(?m)^(\s{2}version:\s*)\S+", rf"\g<1>{OLDER}", cfg.read_text(encoding="utf-8"), count=1),
                   encoding="utf-8")
    code, out = write(root, "request", {"fields": {"claims": [
        {"kind": "expectation", "text": "The system prints a banner on start."}]},
        "body": "Start the system with a banner.\n\n## Provenance\n\nTest."}, change=change, check=False)
    assert code != 0 and f"config asks for framework version {OLDER}" in out, out
    assert not (change / "request.md").is_file() or "banner" not in (change / "request.md").read_text(encoding="utf-8")
