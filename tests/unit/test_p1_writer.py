"""3.4 П1 step 6: the Artifact Writer records a `write` in the journal of its Change."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from deltafuse.core import receipts
from deltafuse.core.artifact_transactions import ArtifactTransactionError
from deltafuse.core.artifact_write import write_artifact
from tests.unit.test_artifact_service import auth_context, product_root  # noqa: F401 - fixtures
from tests.unit.test_artifact_write import TASK, _specified


def test_a_write_is_one_record_of_its_change_without_absolute_paths(tmp_path: Path, repo_root: Path):
    builder = _specified(tmp_path, repo_root, "CHG-740")
    receipt = write_artifact(builder.change_dir, "task", identity="TASK-009", fields=dict(TASK), body="Prose.\n")
    task = builder.change_dir / "tasks" / "TASK-009.md"
    [record] = [r for r in receipts.records(builder.change_dir) if r["kind"] == "write"]
    assert record["by"] == "worker" and record["change"] == "CHG-740"
    assert record["act"]["request_id"] == receipt["request_id"]
    assert record["act"]["result_sha256"] == receipt["result_sha256"]
    assert record["paths"] == {"docs/changes/CHG-740/tasks/TASK-009.md": receipts.file_digest(task)}
    assert str(tmp_path).replace("\\", "/") not in receipts.canonical(record).decode("utf-8")
    assert not list((tmp_path / ".deltafuse" / "receipts").glob("tx-*.json"))  # no receipt files any more
    # The Worker still gets the receipt it always got.
    assert receipt["outcome"] == "committed" and receipt["target"].endswith("tasks/TASK-009.md")


def test_a_request_replayed_in_another_clone_is_found_in_the_change(product_root: Path, auth_context):
    """The WAL is local; the Change's journal travels. A request id the journal holds is the same
    request (its receipt again, nothing written), or a conflict."""
    from deltafuse.core.artifacts import ArtifactService

    (product_root / "slices" / "SLICE-01.md").write_text(
        "---\nid: SLICE-01\nchange: CHG-001\ntitle: Auth Slice\nstatus: draft\nprimary_capability: auth\n"
        "claims:\n  - CR-001\n---\nSlice body\n", encoding="utf-8")
    spec = product_root / "docs" / "spec" / "overview.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Spec Overview\n", encoding="utf-8")
    payload = {"title": "Title", "kind": "feature", "depends_on": [], "requirement_delta": "none",
               "spec_refs": ["docs/spec/overview.md"], "allowed_paths": ["src/app.py"], "forbidden_paths": [],
               "context_budget": {"max_tokens": 10000, "max_files": 5}}
    body = "# TASK-010: Title\n\nBody\n"
    first = ArtifactService(product_root, auth_context).create(
        kind="task", identity="TASK-010", semantic_payload=payload, body=body, request_id="req-fixed-1")
    shutil.rmtree(product_root / ".deltafuse" / "journal")  # a fresh clone has no WAL
    again = ArtifactService(product_root, auth_context).create(
        kind="task", identity="TASK-010", semantic_payload=payload, body=body, request_id="req-fixed-1")
    assert again["request_id"] == first["request_id"] and again["result_sha256"] == first["result_sha256"]
    assert len([r for r in receipts.records(product_root) if r["kind"] == "write"]) == 1
    with pytest.raises(ArtifactTransactionError, match="re-used with different payload"):
        ArtifactService(product_root, auth_context).create(
            kind="task", identity="TASK-010", semantic_payload=payload, body=body + "more\n",
            request_id="req-fixed-1")
