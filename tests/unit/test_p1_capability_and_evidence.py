"""3.4 П1 step 7: a capability record vouches for its own catalog entry; evidence carries the tree."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

from deltafuse.core import manifest, receipts
from deltafuse.core.capability import propose_capability
from deltafuse.core.leash import catalog_entries_vouched, vouched_digests

CATALOG = "docs/spec/_capabilities.yaml"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True, text=True)


def _change(root: Path, change_id: str) -> Path:
    change = root / "docs" / "changes" / change_id
    change.mkdir(parents=True)
    (change / "change.yaml").write_text(f"id: {change_id}\nstatus: analyzing\n", encoding="utf-8")
    return change


def test_two_branches_drafts_merge_into_a_catalog_every_entry_of_which_is_vouched_for(tmp_path: Path):
    """Owner's decision 4: after merging two branches that each added a capability, the catalog's
    bytes match no single record, yet each entry does."""
    root = tmp_path
    (root / "docs" / "spec").mkdir(parents=True)
    (root / CATALOG).write_text(yaml.safe_dump({"schema_version": 3, "domains": {}}, sort_keys=False), encoding="utf-8")
    a, b = _change(root, "CHG-002"), _change(root, "CHG-003")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    before = (root / CATALOG).read_bytes()
    propose_capability(root, "billing.refunds", summary="Refunds", spec="docs/spec/billing/refunds.md", change=a)
    branch_a = yaml.safe_load((root / CATALOG).read_text(encoding="utf-8"))
    (root / CATALOG).write_bytes(before)
    propose_capability(root, "billing.invoices", summary="Invoices", spec="docs/spec/billing/invoices.md", change=b)
    merged = yaml.safe_load((root / CATALOG).read_text(encoding="utf-8"))
    merged["domains"]["billing"]["capabilities"]["refunds"] = branch_a["domains"]["billing"]["capabilities"]["refunds"]
    (root / CATALOG).write_text(yaml.safe_dump(merged, sort_keys=False), encoding="utf-8")

    vouched = vouched_digests(root)
    assert not any(receipts.content_digest((root / CATALOG).read_bytes()) in d for d in [vouched.get(CATALOG, set())])
    assert catalog_entries_vouched(root, base="HEAD", head=None, vouched=vouched)

    merged["domains"]["billing"]["capabilities"]["refunds"]["status"] = "active"  # by hand
    (root / CATALOG).write_text(yaml.safe_dump(merged, sort_keys=False), encoding="utf-8")
    assert not catalog_entries_vouched(root, base="HEAD", head=None, vouched=vouched_digests(root))


def test_evidence_carries_the_tree_and_its_freshness_key(tmp_path: Path, repo_root: Path):
    from deltafuse.core.evidence import run_evidence
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-750", title="Tree").step_through_decompose()
    test_file = tmp_path / "tests" / "test_task-001.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("def test_x():\n    assert False\n", encoding="utf-8")
    red = run_evidence(builder.change_dir, phase="red", task="TASK-001",
                       argv=[sys.executable, "-m", "pytest", "tests/test_task-001.py"],
                       changed_paths=["tests/test_task-001.py"])
    tree = red.payload["tree"]
    assert set(tree) == {"code", "spec"}
    assert manifest.load(builder.change_dir, tree["code"]) == manifest.compute(tmp_path, None, ("code",))["code"]
    assert "tests/test_task-001.py" in manifest.load(builder.change_dir, tree["code"])
    assert manifest.base_revision_of(tree) == manifest.base_revision(tmp_path)
