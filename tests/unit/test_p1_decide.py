"""3.4 П1 step 5: one `decide` record per act of the human, in the journal of its Change."""

from __future__ import annotations

from pathlib import Path

from deltafuse.core import receipts
from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.installer import install
from deltafuse.core.transitions import verdict_stands
from tests.fixtures.change_builder import MockChangeBuilder


def _decides(change_dir: Path) -> list[dict]:
    return [row for row in receipts.records(change_dir) if row["kind"] == "decide"]


def test_a_return_is_one_record_that_moves_nothing(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-730", title="Gap").step_through_decompose().step_declare()
    builder.step_implement()
    change = builder.change_dir
    (change / "verification.md").write_text("# V\n\n- Outcome: spec-gap\n", encoding="utf-8")
    before = len(receipts.records(change))

    return_change(change, to="analyze", note="a row is missing")

    rows = receipts.records(change)
    assert len(rows) == before + 1  # 3.3 wrote a line per rewritten file and one more for the status
    [record] = rows[before:]
    act, paths = record["act"], record["paths"]
    assert (record["kind"], record["by"]) == ("decide", "human")
    # 3.4 П9: the verdict voids from `analyzed`; no status is written. 3.4 П5: the subject, the reason, who
    # decided and the subject as the human saw it (`was`); nothing is moved, so it vouches for no path.
    assert (act["subject"], act["decision"], act["void_from"], act["to"]) == ("routing", "returned", "analyzed",
                                                                            "analyze")
    assert act["note"] == "a row is missing" and act["was"].startswith("sha256:") and record["who"]
    assert paths == {} and (change / "verification.md").is_file() and not (change / "reopened").exists()


def test_a_close_is_one_record_that_names_change_yaml(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-731", title="Close").step_intake().step_analyze()
    before = len(receipts.records(builder.change_dir))
    apply_decision(builder.change_dir, status="rejected", close=True, note="not wanted")
    # 3.4 П9 (decision 1): the verdict, then the archive record; the journal went with the Change.
    [archived] = (tmp_path / "docs" / "archive" / "changes").glob("*-CHG-731")
    verdict, moved = receipts.records(archived)[before:]
    assert (verdict["kind"], verdict["act"]["subject"], verdict["act"]["decision"]) == ("decide", "change", "closed")
    assert verdict["act"]["reason"] == "rejected" and moved["kind"] == "archive"
    assert receipts.chain_errors(archived) == []


def test_a_verdict_no_longer_stands_once_its_file_changed(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-732", title="Stale").step_intake().step_analyze()
    builder.step_specify()
    delta = builder.change_dir / "spec-delta.md"
    rel = "docs/changes/CHG-732/spec-delta.md"
    assert verdict_stands(builder.change_dir, rel=rel, subject="spec", decision="accepted", artifact=delta)
    # 3.4 П9: decide no longer rewrites spec-delta.md, so the fixture's own bytes stand; make them LF
    # first, then give them a CRLF checkout.
    delta.write_bytes(delta.read_bytes().replace(b"\r\n", b"\n"))
    assert verdict_stands(builder.change_dir, rel=rel, subject="spec", decision="accepted", artifact=delta)
    delta.write_bytes(delta.read_bytes().replace(b"\n", b"\r\n"))  # a checkout's line endings: still it
    assert verdict_stands(builder.change_dir, rel=rel, subject="spec", decision="accepted", artifact=delta)
    delta.write_text(delta.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    assert not verdict_stands(builder.change_dir, rel=rel, subject="spec", decision="accepted", artifact=delta)


def test_a_decision_without_a_change_is_a_product_level_record(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    dec = tmp_path / "docs" / "decisions" / "DEC-0007.md"
    dec.write_text("---\nid: DEC-0007\nstatus: proposed\nchange: null\n---\n\n# Use X\n", encoding="utf-8")
    apply_decision(tmp_path, status="accepted", decision="DEC-0007", note="the answer")
    [record] = [r for r in receipts.product_records(tmp_path) if r["kind"] == "decide"]
    assert record["change"] is None and record["act"]["subject"] == "decision:DEC-0007"
    assert record["paths"] == {"docs/decisions/DEC-0007.md": receipts.file_digest(dec)}
    assert verdict_stands  # the reader goes through receipts.decision_rows
    assert receipts.verdict_stands(receipts.decision_rows(tmp_path, None), rel="docs/decisions/DEC-0007.md",
                                   subject="decision:DEC-0007", decision="accepted", artifact=dec)
