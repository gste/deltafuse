"""E2E tests for terminal Change lifecycle paths: rejected and duplicate."""

from pathlib import Path
import yaml
from deltafuse.core.fsm import validate_change_package
from deltafuse.core.installer import install
from deltafuse.core.decide import apply_decision
from tests.fixtures.change_builder import MockChangeBuilder


def test_rejected_change_lifecycle_and_archival(tmp_path: Path, repo_root: Path):
    """Change rejected out-of-scope during Analyze, archived as terminal."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-301", title="Out of Scope Change")
    builder.step_intake(["CR-001"])

    # Analyze finds the change out of scope; the human rejects it (df-gates #6: a hand-set
    # terminal status no longer archives).
    apply_decision(builder.change_dir, status="rejected", close=True, note="Out of scope")

    # 3.4 П9 (decision 1): the close archives the Change; the package is valid there without
    # decomposed tasks.
    assert not builder.change_dir.exists()
    [archived_path] = (tmp_path / "docs" / "archive" / "changes").glob("*-CHG-301")
    assert validate_change_package(archived_path) == []


def test_duplicate_change_lifecycle_and_archival(tmp_path: Path, repo_root: Path):
    """Change identified as duplicate during Intake, archived as terminal."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-302", title="Duplicate Change")
    builder.step_intake(["CR-001"])

    apply_decision(builder.change_dir, status="duplicate", close=True, note="Duplicate of CHG-301")

    assert not builder.change_dir.exists()
    [archived_path] = (tmp_path / "docs" / "archive" / "changes").glob("*-CHG-302")
    assert validate_change_package(archived_path) == []
