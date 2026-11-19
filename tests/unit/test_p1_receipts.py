"""3.4 П1 step 1: one record format, a Change's own journal, product-level records (B-1, B-12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deltafuse.core import receipts
from tests.fixtures.change_builder import record


def _journal(tmp_path: Path, n: int = 3, change: str = "CHG-001") -> Path:
    change_dir = tmp_path / "docs" / "changes" / change
    change_dir.mkdir(parents=True)
    for i in range(n):
        record(change_dir, change, "state", {"artifact": "task", "id": f"TASK-00{i}", "from": "pending", "to": "declared"})
    return change_dir


def _lines(change_dir: Path) -> list[str]:
    return (change_dir / receipts.JOURNAL).read_text(encoding="utf-8").splitlines()


def _put(change_dir: Path, lines: list[str], newline: str = "\n") -> None:
    (change_dir / receipts.JOURNAL).write_bytes((newline.join(lines) + newline).encode("utf-8"))


def test_records_are_numbered_and_linked(tmp_path: Path):
    change_dir = _journal(tmp_path)
    rows = receipts.records(change_dir)
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert rows[0]["prev"] == ""
    assert [r["prev"] for r in rows[1:]] == [r["digest"] for r in rows[:-1]]
    assert all(receipts.intact(r) for r in rows)
    assert receipts.chain_errors(change_dir, "CHG-001") == []


def test_the_digest_is_canonical_json_with_prev_inside(tmp_path: Path):
    row = receipts.records(_journal(tmp_path, 2))[1]
    body = {k: v for k, v in row.items() if k != "digest"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    import hashlib

    assert row["digest"] == hashlib.sha256(raw).hexdigest()
    changed = dict(body, prev="0" * 64)
    assert receipts.record_digest(changed) != row["digest"]


def test_a_lost_line_names_the_change_and_seq(tmp_path: Path):
    change_dir = _journal(tmp_path)
    lines = _lines(change_dir)
    _put(change_dir, [lines[0], lines[2]])
    errors = receipts.chain_errors(change_dir, "CHG-001")
    assert errors and "seq 3" in errors[0] and "missing" in errors[0]


def test_a_reordered_line_is_found(tmp_path: Path):
    change_dir = _journal(tmp_path)
    lines = _lines(change_dir)
    _put(change_dir, [lines[0], lines[2], lines[1]])
    assert any("out of order" in e for e in receipts.chain_errors(change_dir, "CHG-001"))


def test_an_edited_record_is_found(tmp_path: Path):
    change_dir = _journal(tmp_path)
    lines = _lines(change_dir)
    row = json.loads(lines[1])
    row["act"]["to"] = "implemented"
    _put(change_dir, [lines[0], json.dumps(row), lines[2]])
    assert any("edited" in e for e in receipts.chain_errors(change_dir, "CHG-001"))


def test_a_record_of_another_change_is_found(tmp_path: Path):
    ours = _journal(tmp_path, 2)
    theirs = _journal(tmp_path, 1, change="CHG-002")
    _put(ours, _lines(theirs) + _lines(ours)[1:])
    errors = receipts.chain_errors(ours, "CHG-001")
    assert any("belongs to Change 'CHG-002'" in e for e in errors)


def test_a_crlf_checkout_is_the_same_journal(tmp_path: Path):
    change_dir = _journal(tmp_path)
    before = [r["digest"] for r in receipts.records(change_dir)]
    _put(change_dir, _lines(change_dir), newline="\r\n")
    assert [r["digest"] for r in receipts.records(change_dir)] == before
    assert receipts.chain_errors(change_dir, "CHG-001") == []
    record(change_dir, "CHG-001", "state", {"artifact": "slice", "id": "SLICE-01", "from": "draft", "to": "specified"})
    assert receipts.chain_errors(change_dir, "CHG-001") == []
    assert len(receipts.records(change_dir)) == 4


def test_a_damaged_journal_takes_no_new_record(tmp_path: Path):
    change_dir = _journal(tmp_path)
    lines = _lines(change_dir)
    _put(change_dir, [lines[0], lines[2]])
    with pytest.raises(receipts.ReceiptError, match="damaged"):
        record(change_dir, "CHG-001", "state", {"artifact": "task", "id": "TASK-009", "from": "a", "to": "b"})


def test_product_level_records_are_files_named_by_their_digest(tmp_path: Path):
    path, row = receipts.write_product_record(
        tmp_path, kind="init", act={"version": "3.4.0", "content_hash": "x"}, paths={".gitignore": "a" * 64}
    )
    assert path.parent == tmp_path / ".deltafuse" / "receipts"
    assert path.name.endswith(f"-{row['digest'][:12]}.json")
    assert "seq" not in row and "prev" not in row and row["change"] is None
    assert receipts.product_record_errors(path.name, path.read_bytes()) == []
    assert receipts.product_records(tmp_path) == [row]
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["paths"][".gitignore"] = "b" * 64
    assert receipts.product_record_errors(path.name, json.dumps(edited).encode("utf-8"))
    assert receipts.product_record_errors("tx-1.json", path.read_bytes())


def test_record_paths_are_classified(tmp_path: Path):
    kind = receipts.record_path_kind
    assert kind("docs/changes/CHG-001/receipts.jsonl") == "journal"
    assert kind("docs/archive/changes/2026-11-19-CHG-001/receipts.jsonl") == "journal"
    assert kind("docs/changes/CHG-001/manifests/" + "a" * 64 + ".sha256") == "manifest"
    assert kind("docs/archive/changes/x/snapshots/" + "a" * 64) == "snapshot"
    assert kind(".deltafuse/receipts/20261119T120000Z-0123456789ab.json") == "product"
    assert kind(".deltafuse/receipts/tx-123.json") is None
    assert kind("docs/changes/CHG-001/tasks/receipts.jsonl") is None
