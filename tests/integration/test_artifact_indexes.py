"""Integration tests for Change scaffolding and derived coverage (AW-14).

Validates schema-compliant scaffolding and Core-derived coverage serialization. 3.4 П10: change.yaml
keeps no index of its children, so the child-index updates are gone.
"""

from pathlib import Path
import yaml

from deltafuse.core.analyze import write_coverage
from deltafuse.core.artifact_registry import ArtifactRegistry
from deltafuse.core.installer import install
from deltafuse.core.scaffold import scaffold_change
from tests.fixtures.change_builder import MockChangeBuilder


def _init_repo(tmp_path: Path, repo_root: Path) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    return tmp_path


def test_scaffold_change_schema_valid_without_bogus_fields(tmp_path: Path, repo_root: Path):
    root = _init_repo(tmp_path, repo_root)
    change_dir = scaffold_change(root, "CHG-140", route="code", title="Valid Scaffold")

    change_yaml = change_dir / "change.yaml"
    assert change_yaml.is_file()

    data = yaml.safe_load(change_yaml.read_text(encoding="utf-8"))

    # Bogus non-schema fields must NOT exist
    assert "created" not in data
    assert data["route"] == "code"

    # Storage schema validation must pass cleanly
    registry = ArtifactRegistry()
    val_res = registry.validate_storage_schema("change", data)
    assert val_res.valid, f"Scaffolded change.yaml failed schema validation: {val_res.diagnostics}"


def test_coverage_derived_serialization_validation(tmp_path: Path, repo_root: Path):
    b = MockChangeBuilder(tmp_path, change_id="CHG-143", title="Coverage Test").step_intake().step_analyze()

    dest = write_coverage(b.change_dir)
    assert dest.is_file()

    doc = yaml.safe_load(dest.read_text(encoding="utf-8"))
    assert doc["change"] == "CHG-143"
    assert "claims" in doc

    registry = ArtifactRegistry()
    val_res = registry.validate_storage_schema("coverage", doc)
    assert val_res.valid, f"Generated coverage.yaml failed schema validation: {val_res.diagnostics}"
