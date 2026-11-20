"""3.4 П1 step 8: the leash judges the Core's own records, and nothing of 3.3's journals is read.

A Change's journal must extend the one at the base with an intact chain; a manifest and a
declaring-gate copy are named by their content; a product-level record is only ever added; the
shared 3.3 journals are refused unless `init --force` moved them (its record says so).
"""

from __future__ import annotations

import json

from deltafuse.core import receipts
from tests.fixtures.leash_walk import CHANGE, leash, product_at, walk  # noqa: F401 - fixtures


def _violations(root) -> list[str]:
    code, data = leash(root)
    return data.get("violations", [data]) if code else []


def test_a_clean_tree_of_the_walk_has_no_violation(product_at):
    root, _ = product_at("declared")
    assert _violations(root) == []


def test_an_edited_record_of_the_journal_is_refused(product_at):
    root, change = product_at("declared")
    journal = change / receipts.JOURNAL
    lines = journal.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[1])
    row["act"]["to"] = "converged"
    journal.write_text("\n".join([lines[0], json.dumps(row), *lines[2:]]) + "\n", encoding="utf-8")
    found = _violations(root)
    assert any("receipts.jsonl" in v and "append-only" in v for v in found), found


def test_an_edited_manifest_and_an_edited_copy_are_refused(product_at):
    root, change = product_at("declared")
    manifest_file = sorted((change / receipts.MANIFESTS).glob("*.sha256"))[0]
    manifest_file.write_text(manifest_file.read_text(encoding="utf-8") + "0" * 64 + "  src/forged.py\n",
                             encoding="utf-8")
    copies = sorted((change / receipts.SNAPSHOTS).glob("*"))
    if copies:
        copies[0].write_bytes(copies[0].read_bytes() + b"# edited\n")
    found = _violations(root)
    assert any(manifest_file.name in v and "rebuild" in v for v in found), found
    if copies:
        assert any(copies[0].name in v and "digest of its content" in v for v in found), found


def test_a_product_level_record_is_only_ever_added(product_at):
    from tests.fixtures.leash_walk import commit

    root, _ = product_at("declared")
    path, _ = receipts.write_product_record(root, kind="decide", act={"verdict": "decision", "status": "accepted",
                                                                       "id": "DEC-0001"}, paths={})
    assert _violations(root) == []  # a new record is the Core's
    commit(root, "a verdict")
    record = json.loads(path.read_text(encoding="utf-8"))
    record["act"]["status"] = "rejected"
    path.write_text(json.dumps(record), encoding="utf-8")
    assert any("only ever added" in v for v in _violations(root))
    path.unlink()
    assert any("only ever added" in v for v in _violations(root))


def test_a_3_3_journal_name_is_still_not_the_workers(product_at):
    root, _ = product_at("declared")
    (root / ".deltafuse" / "transitions.jsonl").write_text("{}\n", encoding="utf-8")
    from deltafuse.core.leash import check_paths

    found = check_paths([".deltafuse/transitions.jsonl"], product_root=root, base="HEAD", head=None)
    assert found and "Core-owned" in found[0]
