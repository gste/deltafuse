"""3.4 П1 step 6: the Artifact Writer records a `write` in the journal of its Change."""

from __future__ import annotations

from pathlib import Path


from deltafuse.core import receipts
from deltafuse.core.writer import write_artifact
from tests.unit.test_artifact_write import TASK, _specified


def test_a_write_is_one_record_of_its_change_without_absolute_paths(tmp_path: Path, repo_root: Path):
    builder = _specified(tmp_path, repo_root, "CHG-740")
    receipt = write_artifact(builder.change_dir, "task", identity="TASK-009", fields=dict(TASK), body="Prose.\n")
    task = builder.change_dir / "tasks" / "TASK-009.md"
    [record] = [r for r in receipts.records(builder.change_dir) if r["kind"] == "write" and r["act"]["artifact"] == "task"]
    assert record["by"] == "worker" and record["change"] == "CHG-740"
    # 3.4 П10: four keys; the paths are the file and (until the index goes) change.yaml it joined
    assert record["act"] == {"artifact": "task", "id": "TASK-009", "operation": "create", "fields": sorted(TASK)}
    assert record["paths"] == {"docs/changes/CHG-740/tasks/TASK-009.md": receipts.file_digest(task),
                               "docs/changes/CHG-740/change.yaml": receipts.file_digest(builder.change_dir / "change.yaml")}
    assert str(tmp_path).replace("\\", "/") not in receipts.canonical(record).decode("utf-8")
    assert not list((tmp_path / ".deltafuse" / "receipts").glob("tx-*.json"))  # no receipt files any more
    assert receipt["operation"] == "create" and receipt["target"].endswith("tasks/TASK-009.md")
    assert not (tmp_path / ".deltafuse" / "journal").exists()  # no write-ahead log
