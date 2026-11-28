"""3.4 П1 step 9: `init --force` on a 3.3 product - the hard switch.

The services (deposit, account, debitcard) run 3.3.14 with an archived Change, the shared 3.3
journals and the enforce hook. 3.3.14's `init` added `.gitignore` lines its own hook then refused,
so every upgrade needed `git commit --no-verify`. On 3.4 `init --force` moves the old journals byte
for byte to docs/archive/legacy-3.3/, writes an `init` record of what it wrote and moved, and the
upgrade commit passes the hook by that record. Until then a 3.4 Core refuses the product in one
sentence: `deltafuse init --force`.
"""

from __future__ import annotations

import pytest

import json
import re
from pathlib import Path

import yaml

from deltafuse.core import receipts
from deltafuse.core.installer import install
from tests.fixtures.leash_walk import REPO_ROOT, cli, commit, git, leash, put, set_workflow

LEGACY = {
    ".deltafuse/transitions.jsonl": b'{"kind": "transition", "change": "CHG-001", "gate": "intake"}\n',
    ".deltafuse/gate-journal.jsonl": b'{"receipt_version": 2, "kind": "spec", "status": "accepted"}\n',
    ".deltafuse/journal-head": b"0" * 64 + b"\n",
    ".deltafuse/receipts/tx-0123abcd.json": b'{"target": "docs/changes/CHG-001/tasks/TASK-001.md"}',
    ".deltafuse/snapshots/" + "a" * 64: b"X = 1\r\n",
}


def _a_3_3_product(root: Path, commands: list[str] | None = None) -> None:
    """What a 3.3.14 service looks like at the upgrade: an archived Change without a journal of its
    own, the shared journals, an older pin, a .gitignore from before 3.3.14, `workflow.test_commands`
    (the services: `mvn -B test`) in place of 3.4's `workflow.tests`, committed."""
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    install(target_dir=root, framework_root=REPO_ROOT)
    set_workflow(root, leash="enforce")
    install(target_dir=root, framework_root=REPO_ROOT)  # the enforce hook
    set_workflow(root, tests=None, test_commands=commands or ["mvn -B test"])
    for path in (root / ".deltafuse" / "receipts").glob("*.json"):
        path.unlink()  # 3.3 wrote no init record
    archived = root / "docs" / "archive" / "changes" / "2026-11-01-CHG-001-first"
    put(root, f"{archived.relative_to(root).as_posix()}/change.yaml", "id: CHG-001-first\nstatus: archived\n")
    put(root, f"{archived.relative_to(root).as_posix()}/request.md", "# Request\n")
    for rel, data in LEGACY.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    wal = root / ".deltafuse" / "journal"
    wal.mkdir(exist_ok=True)
    (wal / "tx-1.json").write_text(json.dumps({"transaction_id": "tx-1", "state": "committed"}), encoding="utf-8")
    gitignore = root / ".gitignore"
    gitignore.write_text("".join(line + "\n" for line in gitignore.read_text(encoding="utf-8").splitlines()
                                 if line not in (".deltafuse/tmp/", ".deltafuse/journal/")), encoding="utf-8")
    lock = root / ".deltafuse" / "lock.yaml"
    lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, lock.read_text(encoding="utf-8")),
                    encoding="utf-8")
    commit(root, "the product on 3.3.14")


def test_before_the_switch_next_refuses_and_says_what_to_do(tmp_path: Path):
    root = tmp_path / "svc"
    _a_3_3_product(root)
    code, out = cli("next", root, check=False)
    assert code != 0 and "init <product-root> --force" in out, out


def test_the_upgrade_moves_the_old_journals_and_its_commit_passes_the_hook(tmp_path: Path):
    root = tmp_path / "svc"
    _a_3_3_product(root)
    base = git(root, "rev-parse", "HEAD").stdout.strip()

    code, out = cli("init", root, "--force")
    assert "docs/archive/legacy-3.3/" in out and "git add -f" in out, out
    for rel, data in LEGACY.items():
        assert not (root / rel).exists(), rel
        assert (root / receipts.LEGACY_HOME / rel.removeprefix(".deltafuse/")).read_bytes() == data, rel
    assert not (root / ".deltafuse" / "journal").exists()
    [record] = receipts.product_records(root)
    assert record["kind"] == "init" and record["by"] == "human"
    assert record["paths"][".deltafuse/transitions.jsonl"] == receipts.DELETED
    assert record["paths"]["docs/archive/legacy-3.3/transitions.jsonl"] == receipts.content_digest(
        LEGACY[".deltafuse/transitions.jsonl"])
    assert record["paths"][".gitignore"] == receipts.file_digest(root / ".gitignore")
    assert ".deltafuse/tmp/" in (root / ".gitignore").read_text(encoding="utf-8")
    # 3.4 П3 (section 11): the one Maven command becomes the human's templates.
    workflow = yaml.safe_load((root / ".deltafuse" / "config.yaml").read_text(encoding="utf-8"))["workflow"]
    assert "test_commands" not in workflow and workflow["leash"] == "enforce"
    assert workflow["tests"] == {
        "kind": "maven", "suite": "mvn -B test",
        "select": "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}", "check": "python {script}"}
    assert "workflow.test_commands -> workflow.tests" in out, out
    # The archived Change of 3.3 is history as it is: no journal is made up for it.
    assert not list((root / "docs" / "archive" / "changes").glob("*/receipts.jsonl"))

    # The upgrade commit passes the enforce hook - no --no-verify.
    proc = commit(root, "upgrade DeltaFuse to 3.4", verify=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # ... and CI judges the range the same way.
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data
    code, out = cli("next", root, check=False)
    assert code == 0, out


def test_before_the_switch_the_core_names_the_block_for_the_old_test_commands(tmp_path: Path):
    """A product whose pin already is 3.4 but whose config still holds `test_commands`: the Core
    refuses it and names the block `init --force` would write."""
    root = tmp_path / "svc"
    _a_3_3_product(root)
    from deltafuse.core.config import validate_config

    [error] = [e for e in validate_config(root) if "removed in 3.4" in e]
    assert 'suite: "mvn -B test"' in error and "init --force" in error, error


def test_two_test_commands_stop_the_switch_and_ask_for_the_block(tmp_path: Path):
    """Which of two commands is the whole suite, and how a task's tests are picked, is the human's."""
    root = tmp_path / "svc"
    _a_3_3_product(root, ["mvn -B test", "python -m pytest scripts"])
    code, out = cli("init", root, "--force", check=False)
    assert code != 0 and "several commands" in out and "workflow.tests" in out, out
    assert (root / ".deltafuse" / "transitions.jsonl").is_file()  # nothing moved
    assert "test_commands" in (root / ".deltafuse" / "config.yaml").read_text(encoding="utf-8")


def test_an_open_writer_transaction_stops_the_switch(tmp_path: Path):
    root = tmp_path / "svc"
    _a_3_3_product(root)
    (root / ".deltafuse" / "journal" / "tx-2.json").write_text(
        json.dumps({"transaction_id": "tx-2", "state": "published"}), encoding="utf-8")
    code, out = cli("init", root, "--force", check=False)
    assert code != 0 and "tx-2.json" in out, out
    assert (root / ".deltafuse" / "transitions.jsonl").is_file()  # nothing moved


def test_a_hand_edit_riding_on_the_upgrade_is_still_refused(tmp_path: Path):
    root = tmp_path / "svc"
    _a_3_3_product(root)
    cli("init", root, "--force")
    gitignore = root / ".gitignore"
    gitignore.write_text(gitignore.read_text(encoding="utf-8") + "src/\n", encoding="utf-8")
    proc = commit(root, "upgrade plus a hand edit", verify=True)
    assert proc.returncode != 0 and ".gitignore" in proc.stdout + proc.stderr


@pytest.mark.parametrize("status", ["analyzed", "rejected"])
def test_a_3_3_product_with_a_change_in_docs_changes_is_refused_with_the_pinned_cores_commands(
    tmp_path: Path, status: str
):
    """3.4 П9 (section 6): a Change is active by its place. A 3.3 Change still in docs/changes/ -
    open, or closed by 3.3's `decide --close` and not archived - stops the switch, and the refusal
    names the 3.3 Core's commands: finish or close it, then `deltafuse archive`. No Change is carried
    across on the fly."""
    root = tmp_path / "svc"
    _a_3_3_product(root)
    put(root, "docs/changes/CHG-002-open/change.yaml", f"id: CHG-002-open\nstatus: {status}\n")
    put(root, "docs/changes/CHG-002-open/request.md", "# Request\n")
    commit(root, "a 3.3 Change in flight")
    code, out = cli("init", root, "--force", check=False)
    assert code != 0 and "CHG-002-open" in out and "deltafuse archive <change-dir>" in out, out
    assert (root / ".deltafuse" / "transitions.jsonl").is_file()  # nothing moved


def test_a_3_4_product_with_an_active_change_is_refused_with_done_and_close(tmp_path: Path):
    """The same guard on a 3.4 product: `done` closes a converged Change, `decide --close` any other."""
    from tests.fixtures.change_builder import MockChangeBuilder

    root = tmp_path / "svc"
    root.mkdir()
    install(target_dir=root, framework_root=REPO_ROOT)
    MockChangeBuilder(root, change_id="CHG-003").step_intake()
    lock = root / ".deltafuse" / "lock.yaml"
    lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "cd" * 32, lock.read_text(encoding="utf-8")),
                    encoding="utf-8")
    code, out = cli("init", root, "--force", check=False)
    assert code != 0 and "CHG-003" in out and "deltafuse done <change-dir>" in out and "--close" in out, out
