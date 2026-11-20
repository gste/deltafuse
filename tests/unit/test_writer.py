"""The Artifact Writer = one file and one `write` record (3.4 П10 step 4, section 2.6, М3).

What replaced the transaction layer (journal, request id, recovery, authorisation context, JSON
Pointer patches): the write is checked against the model, the file is replaced atomically, one record
names it. The same write again is a no-op; a write cut between the file and its record is finished by
running it again; a file edited by hand takes only a whole write.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core import receipts
from deltafuse.core.writer import Refused, WriterError, write
from tests.unit.test_p10_change_model import fresh, intake, write as cli_write, write_records


def _routing(*claims: str) -> dict:
    return {"fields": {"claims": {c: {"primary_capability": "system.core"} for c in claims}}}


def test_a_write_creates_then_merges_fields_over_the_file(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds", "never negative")
    created = write(d.change, "routing", _routing("CR-001", "CR-002"))
    assert created["operation"] == "create" and created["target"].endswith("routing.yaml")
    data = yaml.safe_load((d.change / "routing.yaml").read_text(encoding="utf-8"))
    assert list(data) == ["change", "claims"] and data["change"] == d.change.name  # the model's order
    rows = write_records(d)
    assert rows[-1]["act"] == {"artifact": "routing", "id": "routing", "operation": "create", "fields": ["claims"]}
    rel = receipts.rel_to(d.root, d.change / "routing.yaml")
    assert rows[-1]["paths"] == {rel: receipts.file_digest(d.change / "routing.yaml")}

    write(d.change, "change", {"fields": {"title": "Fees"}})
    change = yaml.safe_load((d.change / "change.yaml").read_text(encoding="utf-8"))
    assert change["title"] == "Fees" and change["intent"] == "feature"  # the other fields stay


def test_the_same_write_again_is_a_no_op_without_a_record(tmp_path: Path):
    d = fresh(tmp_path)
    write(d.change, "change", {"fields": {"title": "A"}})
    before = len(write_records(d))
    again = write(d.change, "change", {"fields": {"title": "A"}})
    assert again["operation"] == "unchanged" and len(write_records(d)) == before


def test_a_write_cut_before_its_record_is_finished_by_running_it_again(tmp_path: Path, monkeypatch):
    d = fresh(tmp_path)
    real = receipts.append

    def cut(*args, **kwargs):
        raise receipts.ReceiptError("the process died here")

    monkeypatch.setattr(receipts, "append", cut)
    with pytest.raises(receipts.ReceiptError):
        write(d.change, "change", {"fields": {"title": "Half"}})
    assert "Half" in (d.change / "change.yaml").read_text(encoding="utf-8")  # the file, no record
    monkeypatch.setattr(receipts, "append", real)
    again = write(d.change, "change", {"fields": {"title": "Half"}})
    assert again["operation"] == "update"
    rows = write_records(d)
    assert len(rows) == 1 and rows[0]["paths"][receipts.rel_to(d.root, d.change / "change.yaml")] == \
        receipts.file_digest(d.change / "change.yaml")


def test_a_hand_edited_file_takes_only_a_whole_write(tmp_path: Path):
    d = fresh(tmp_path)
    intake(d, "adds")
    write(d.change, "routing", _routing("CR-001"))
    path = d.change / "routing.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# by hand\n", encoding="utf-8")
    with pytest.raises(Refused) as refused:
        write(d.change, "routing", {"fields": {}})
    assert "edited by hand" in str(refused.value) and "claims" in str(refused.value)
    write(d.change, "routing", _routing("CR-001"))  # every field: written whole, with its record
    assert "# by hand" not in path.read_text(encoding="utf-8")
    assert write_records(d)[-1]["paths"][receipts.rel_to(d.root, path)] == receipts.file_digest(path)


def test_the_envelope_names_no_path_and_no_request_id(tmp_path: Path):
    d = fresh(tmp_path)
    for key, value in (("target", "coverage.yaml"), ("request_id", "req-1")):
        with pytest.raises(Refused) as refused:
            write(d.change, "change", {key: value, "fields": {"title": "x"}})
        assert refused.value.problems[0].path == f"/{key}"
    with pytest.raises(Refused, match="not a kind the Worker writes"):
        write(d.change, "coverage", {"fields": {}})
    with pytest.raises(Refused, match="Core's"):
        write(d.change, "change", {"fields": {"id": "CHG-999"}})
    with pytest.raises(Refused, match="not a field"):
        write(d.change, "change", {"fields": {"colour": "blue"}})


def test_a_task_and_a_decision_get_the_next_number(tmp_path: Path):
    d = fresh(tmp_path)
    first = write(d.change, "decision", {"fields": {"title": "Where", "kind": "architecture", "affects": {
        "capabilities": ["system.core"], "spec_refs": ["docs/spec/core.md"]}}, "body": "Where?"})
    second = write(d.change, "decision", {"fields": {"title": "When", "kind": "architecture", "affects": {
        "capabilities": [], "spec_refs": []}}})
    assert (first["id"], second["id"]) == ("DEC-0001", "DEC-0002")
    meta = yaml.safe_load((d.root / "docs" / "decisions" / "DEC-0001.md").read_text(encoding="utf-8").split("---")[1])
    assert meta["status"] == "proposed" and meta["change"] == d.change.name and meta["owner"] == "human"


def test_the_cli_exits_0_1_2(tmp_path: Path):
    d = fresh(tmp_path)
    code, out = cli_write(d, "change", {"fields": {"title": "Fine"}})
    assert code == 0 and "update" in out, out
    code, out = cli_write(d, "change", {"fields": {"intent": "nonsense"}})
    assert code == 1 and "/intent" in out and "feature" in out, out  # the field, its valid values
    code, out = d.cli("artifact", "write", "--kind", "change", "--change", d.root / "nowhere", "--input",
                      d.root / "missing.json")
    assert code == 2, out


def test_a_closed_change_is_not_written(tmp_path: Path):
    d = fresh(tmp_path)
    code, out = d.cli("decide", d.change, "--close", "--status", "rejected", "--note", "no")
    assert code == 0, out
    archived = next((d.root / "docs" / "archive" / "changes").iterdir())
    with pytest.raises(WriterError):
        write(archived, "change", {"fields": {"title": "late"}})
