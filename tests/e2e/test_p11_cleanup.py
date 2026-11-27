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


def test_a_clean_upgrade_passes_by_the_record_of_what_init_saw(tmp_path: Path):
    """u2: nothing on the disk but what the base holds; the record carries `was`, and the commit passes the hook."""
    from deltafuse.core import receipts

    root = tmp_path / "p"
    base = _enforced_product(root)
    earlier = {r["digest"] for r in receipts.product_records(root)}
    cli("init", root, "--force")
    [record] = [r for r in receipts.product_records(root) if r["digest"] not in earlier]
    assert set(record["act"]["was"]) == set(record["paths"]), record
    assert record["act"]["was"][".deltafuse/config.yaml"] == receipts.content_digest(
        git(root, "show", "HEAD:.deltafuse/config.yaml").stdout.encode("utf-8"))
    proc = commit(root, "upgrade", verify=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data


def test_an_allowance_then_init_in_one_range_pass_by_the_chain(tmp_path: Path):
    """The human allows the edit, then upgrades: `init` saw the allowed bytes, so the chain vouches for the result."""
    root = tmp_path / "p"
    base = _enforced_product(root)
    set_workflow(root, code_roots=["src/**", "pom.xml"])
    cli("decide", root, "--allow", ".deltafuse/config.yaml", "--note", "pom.xml is code")
    cli("init", root, "--force")
    proc = commit(root, "allowed edit and upgrade", verify=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data


def test_a_record_of_init_without_was_saw_nothing(tmp_path: Path):
    """A record of the branches before П11 vouches for no path: the path is judged by the base (no migration)."""
    import json

    from deltafuse.core import receipts

    root = tmp_path / "p"
    _enforced_product(root)
    set_workflow(root, code_roots=["src/**", "pom.xml"])
    earlier = set((root / ".deltafuse" / "receipts").glob("*.json"))
    cli("init", root, "--force")
    [path] = set((root / ".deltafuse" / "receipts").glob("*.json")) - earlier
    record = json.loads(path.read_text(encoding="utf-8"))
    del record["act"]["was"]
    record["digest"] = receipts.record_digest(record)
    path.unlink()
    (path.parent / f"{path.name[:16]}-{record['digest'][:12]}.json").write_bytes(receipts.canonical(record) + b"\n")
    proc = commit(root, "upgrade", verify=True)
    assert proc.returncode != 0 and "--allow .deltafuse/config.yaml" in proc.stdout + proc.stderr


def test_paths_in_config_is_an_unknown_key(tmp_path: Path):
    from deltafuse.core.config import validate_config

    install(target_dir=tmp_path, framework_root=REPO_ROOT)
    cfg = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["paths"] = {"intake": "docs/intake", "changes": "docs/changes"}
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert any("unknown top-level keys ['paths']" in e for e in validate_config(tmp_path))


def test_a_lock_with_a_workflow_section_is_not_a_lock():
    from deltafuse.core.schemas import SchemaRegistry

    lock = {"schema_version": 3,
            "framework": {"version": "9.9.9", "source": "deltafuse://v9.9.9", "content_hash": "sha256:" + "0" * 64},
            "workflow": {"auto_accept_decisions": False}}
    assert SchemaRegistry().validate("lock", lock)


def test_the_dead_keys_leave_config_with_the_upgrade_and_its_commit_passes_the_hook(tmp_path: Path):
    """A product of the branches before П11: config with `paths:` and `auto_accept_decisions`, a lock with `workflow:`.
    `init --force` takes them out; its record saw the committed config, so the hooked commit passes."""
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    put(root, "src/app.py", "X = 1\n")
    install(target_dir=root, framework_root=REPO_ROOT)
    commit(root, "baseline")
    set_workflow(root, leash="enforce", auto_accept_decisions=False)
    cfg = root / ".deltafuse" / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8") + "paths:\n  changes: docs/changes\n", encoding="utf-8")
    install(target_dir=root, framework_root=REPO_ROOT)  # the hook
    lock = root / ".deltafuse" / "lock.yaml"
    lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, lock.read_text(encoding="utf-8"))
                    + "workflow:\n  auto_accept_decisions: false\n", encoding="utf-8")
    commit(root, "setup: a product of the branches before П11")
    base = git(root, "rev-parse", "HEAD").stdout.strip()

    code, out = cli("init", root, "--force")
    assert "removed from .deltafuse/config.yaml (nothing read them): workflow.auto_accept_decisions, paths" in out, out
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert "paths" not in data and "auto_accept_decisions" not in data["workflow"], data
    assert data["workflow"]["leash"] == "enforce"
    proc = commit(root, "upgrade", verify=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data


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


def test_the_clones_own_state_stays_out_of_a_commit(tmp_path: Path):
    """The mutation lock (while a command holds it) and the bench's journal are the clone's, not the product's:
    `git add -A` in that moment takes neither (П6's finding; owner's decision 3: `.deltafuse/tmp/`)."""
    from deltafuse.bench.journal import JOURNAL_JSONL
    from deltafuse.core.artifact_lock import ProductMutationLock

    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    install(target_dir=root, framework_root=REPO_ROOT)
    commit(root, "baseline")
    with ProductMutationLock(root):
        journal = root / JOURNAL_JSONL
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text("{}\n", encoding="utf-8")
        assert git(root, "status", "--porcelain", "--untracked-files=all").stdout.strip() == ""


def test_the_documents_promise_nothing_the_core_does_not_do():
    """П11 section 1.6: no command writes a typed delta (B-10), `verification.md` went in П5, the dead keys went in
    step 3, and testing-strategy.md described 2.0 (owner's decision 6: tests/README.md is the strategy)."""
    docs = [*REPO_ROOT.glob("README*.md"), *(REPO_ROOT / "docs").rglob("*.md"),
            *(REPO_ROOT / "process" / "skills").rglob("SKILL.md"), *(REPO_ROOT / "src" / "deltafuse" / "assets").rglob("*.md")]
    texts = {path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8") for path in docs}
    assert [rel for rel, text in texts.items() if re.search(r"typed delta|типизированн\w* (дельт|Delta|набор)|дельты строго", text, re.I)] == []
    assert [rel for rel, text in texts.items() if "verification.md" in text] == []
    assert [rel for rel, text in texts.items() if "DeltaFuse 2.0" in text] == []
    lock_words = [rel for rel, text in texts.items() if re.search(r"lock\.yaml`[^.]*auto_accept", text)]
    assert lock_words == [], lock_words
    assert not (REPO_ROOT / "docs" / "testing-strategy.md").exists()
