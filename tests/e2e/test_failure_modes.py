"""E2E deterministic test: Edge cases, gate rejections, and DAG cycles.

3.4 П10 (section 2.9): a file of a Worker kind is the bytes its last write recorded - its shape and links
were checked by the Writer - so a gate names a hand edit as such; what the Core writes (coverage.yaml) it
writes again from the routing."""

from pathlib import Path

import pytest
import yaml

from deltafuse.core.fsm import validate_change_package
from deltafuse.core.installer import install
from deltafuse.core.protocol import done
from deltafuse.core.writer import Refused, write_artifact
from tests.fixtures.change_builder import MockChangeBuilder


def test_cyclic_tasks_are_refused_at_write(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-102", title="Cyclic Tasks")
    builder.step_intake().step_analyze().step_specify()
    task = {"slice": "system.core", "title": "t", "requirement_delta": "none",
            "spec_refs": ["docs/spec/core.md#REQ-01"], "allowed_paths": ["src/core.py"]}
    write_artifact(builder.change_dir, "task", identity="TASK-001", fields={**task, "depends_on": []}, body="x")
    write_artifact(builder.change_dir, "task", identity="TASK-002", fields={**task, "depends_on": ["TASK-001"]},
                   body="x")
    with pytest.raises(Refused, match="cycle"):
        write_artifact(builder.change_dir, "task", identity="TASK-001", fields={**task, "depends_on": ["TASK-002"]},
                       body="x")


def test_an_orphan_claim_written_into_coverage_is_written_over_by_the_core(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-103", title="Orphan Claim")
    builder.step_intake(claims=["CR-001"])
    builder.step_analyze()

    cov_path = builder.change_dir / "coverage.yaml"
    cov_data = yaml.safe_load(cov_path.read_text(encoding="utf-8"))
    cov_data["claims"]["CR-999"] = {"slice": "system.core", "tasks": ["TASK-001"]}
    cov_path.write_text(yaml.safe_dump(cov_data), encoding="utf-8")

    data, code = done(builder.change_dir)
    assert code == 0 and "gate analyzed" in data["recorded"], data
    assert "CR-999" not in cov_path.read_text(encoding="utf-8")


def test_request_md_missing_fails_validation(tmp_path: Path, repo_root: Path):
    """P7.5: Missing request.md breaks Intake invariant and fails validation."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-104", title="Missing Request")
    builder.step_intake(claims=["CR-001"])

    (builder.change_dir / "request.md").unlink()
    errors = validate_change_package(builder.change_dir)
    assert any("Missing required request.md" in e for e in errors)


def test_request_md_claim_tampering_is_named_a_hand_edit(tmp_path: Path, repo_root: Path):
    """P7.5: silently removing a claim from request.md. 3.4 П10: claims are fixed once Intake closes; a
    request.md whose bytes no write recorded was edited by hand, and the gate says so."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-105", title="Tampered Request")
    builder.step_intake(claims=["CR-001", "CR-002"])
    builder.step_analyze(slices=["system.core"])

    (builder.change_dir / "request.md").write_text("# Request\n- CR-002: Description for CR-002\n", encoding="utf-8")

    errors = validate_change_package(builder.change_dir)
    assert any("request.md was written by hand" in e for e in errors), errors
