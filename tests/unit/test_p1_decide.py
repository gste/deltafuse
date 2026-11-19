"""3.4 П1 step 5: one `decide` record per act of the human, in the journal of its Change."""

from __future__ import annotations

from pathlib import Path

from deltafuse.core import receipts
from deltafuse.core.decide import apply_decision
from deltafuse.core.installer import install
from deltafuse.core.transitions import receipt_chain_errors, verdict_stands
from tests.fixtures.change_builder import MockChangeBuilder


def _decides(change_dir: Path) -> list[dict]:
    return [row for row in receipts.records(change_dir) if row["kind"] == "decide"]


def test_a_gap_reopen_is_one_record_with_every_byte_it_moved_or_rewrote(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-730", title="Gap").step_through_decompose().step_declare()
    builder.step_implement()
    change = builder.change_dir
    (change / "verification.md").write_text("# V\n\n- Outcome: spec-gap\n", encoding="utf-8")
    before = len(receipts.records(change))

    apply_decision(change, status="reopened", gap="spec-gap", note="a row is missing")

    rows = receipts.records(change)
    assert len(rows) == before + 1  # 3.3 wrote a line per rewritten file and one more for the status
    [record] = rows[before:]
    act, paths = record["act"], record["paths"]
    assert (record["kind"], record["by"]) == ("decide", "human")
    assert (act["verdict"], act["status"], act["rewind"], act["from"], act["to"]) == (
        "gap", "reopened", "gap", "implemented", "analyzing")
    rel = "docs/changes/CHG-730"
    assert paths[f"{rel}/verification.md"] == receipts.DELETED
    assert paths[f"{rel}/reopened/verify.1/verification.md"] == receipts.file_digest(
        change / "reopened" / "verify.1" / "verification.md")
    assert paths[f"{rel}/evidence/green/TASK-001.yaml"] == receipts.DELETED
    assert paths[f"{rel}/tasks/TASK-001.md"] == receipts.file_digest(change / "tasks" / "TASK-001.md")
    assert paths[f"{rel}/change.yaml"] == receipts.file_digest(change / "change.yaml")
    assert set(record["tree"]) == {"code", "spec", "change"}
    assert receipt_chain_errors(tmp_path, change) == []


def test_a_close_is_one_record_that_names_change_yaml(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-731", title="Close").step_intake().step_analyze()
    before = len(receipts.records(builder.change_dir))
    apply_decision(builder.change_dir, status="rejected", close=True, note="not wanted")
    [record] = receipts.records(builder.change_dir)[before:]
    assert record["act"]["verdict"] == "close" and record["act"]["to"] == "rejected"
    rel = "docs/changes/CHG-731/change.yaml"
    assert verdict_stands(builder.change_dir, rel=rel, verdict="close", status="rejected",
                          artifact=builder.change_dir / "change.yaml")
    assert receipt_chain_errors(tmp_path, builder.change_dir) == []


def test_a_verdict_no_longer_stands_once_its_file_changed(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-732", title="Stale").step_intake().step_analyze()
    builder.step_specify()
    delta = builder.change_dir / "spec-delta.md"
    rel = "docs/changes/CHG-732/spec-delta.md"
    assert verdict_stands(builder.change_dir, rel=rel, verdict="spec", status="accepted", artifact=delta)
    delta.write_bytes(delta.read_bytes().replace(b"\n", b"\r\n"))  # a checkout's line endings: still it
    assert verdict_stands(builder.change_dir, rel=rel, verdict="spec", status="accepted", artifact=delta)
    delta.write_text(delta.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    assert not verdict_stands(builder.change_dir, rel=rel, verdict="spec", status="accepted", artifact=delta)


def test_a_decision_without_a_change_is_a_product_level_record(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    dec = tmp_path / "docs" / "decisions" / "DEC-0007.md"
    dec.write_text("---\nid: DEC-0007\nstatus: proposed\nchange: null\n---\n\n# Use X\n", encoding="utf-8")
    apply_decision(tmp_path, status="accepted", decision="DEC-0007")
    [record] = [r for r in receipts.product_records(tmp_path) if r["kind"] == "decide"]
    assert record["change"] is None and record["act"]["id"] == "DEC-0007"
    assert record["paths"] == {"docs/decisions/DEC-0007.md": receipts.file_digest(dec)}
    assert verdict_stands  # the reader goes through receipts.decision_rows
    assert receipts.verdict_stands(receipts.decision_rows(tmp_path, None), rel="docs/decisions/DEC-0007.md",
                                   verdict="decision", status="accepted", artifact=dec)
