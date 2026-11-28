"""Unit tests for ArtifactRegistry schema resolution and structured validation (AW-03)."""

from deltafuse import __version__ as FW_VERSION
from pathlib import Path
import pytest

from deltafuse.core.artifact_registry import (
    ArtifactRegistry,
    ArtifactRegistryError,
)


def test_unsupported_kind_rejected():
    """3.4 П10: the descriptors are gone; a kind is the model's, its schema the registry's."""
    registry = ArtifactRegistry()
    with pytest.raises(ArtifactRegistryError, match="Unsupported"):
        registry.get_storage_schema("nonexistent_kind")


def test_structured_diagnostics_format():
    registry = ArtifactRegistry()
    invalid_task = {
        "id": "INVALID-ID",
        "change": "CHG-001",
        "slice": "system.core",
        "depends_on": [],
        "requirement_delta": "changes",
        "spec_refs": ["docs/spec/auth.md#REQ-01"],
        "allowed_paths": ["src/auth.py"],
        "forbidden_paths": ["src/billing.py"],
        "context_budget": {"max_tokens": 16000, "max_files": 24},
    }
    res = registry.validate_storage_schema("task", invalid_task)
    assert not res.valid
    assert len(res.diagnostics) > 0
    diag = res.diagnostics[0]
    assert hasattr(diag, "code")
    assert hasattr(diag, "path")
    assert hasattr(diag, "message")


def test_reference_validation_scope(tmp_path: Path):
    """3.4 П10: a task's links are the model's check at write (core/model.py), with the Change on disk."""
    from deltafuse.core.model import reference_problems

    task_payload = {
        "id": "TASK-001", "change": "CHG-001", "slice": "SLICE-99", "depends_on": [],
        "requirement_delta": "none", "spec_refs": [], "allowed_paths": ["src/auth.py"], "context_budget": {"max_tokens": 16000, "max_files": 24},
    }
    found = reference_problems("task", tmp_path, tmp_path, "TASK-001", task_payload)
    assert [p.path for p in found] == ["/slice"] and "SLICE-99" in found[0].message


def test_aw31_verify_product_lock_rejects_version_and_content_hash_mismatch(tmp_path):
    from deltafuse.core.artifact_registry import ArtifactRegistry, ArtifactRegistryError
    from deltafuse.core.assets import get_installed_lock_hash

    reg = ArtifactRegistry()
    lock_dir = tmp_path / ".deltafuse"
    lock_dir.mkdir(parents=True)
    lock_file = lock_dir / "lock.yaml"

    # Valid lock
    lock_file.write_text(
        "schema_version: 3\n"
        "framework:\n"
        f"  version: {FW_VERSION}\n"
        "  source: deltafuse\n"
        f"  content_hash: {get_installed_lock_hash()}\n",
        encoding="utf-8",
    )
    reg.verify_product_lock(tmp_path)

    # Test 1: Mismatched version 99.99.99
    lock_file.write_text(
        "schema_version: 3\n"
        "framework:\n"
        "  version: 99.99.99\n"
        "  source: deltafuse\n"
        f"  content_hash: {get_installed_lock_hash()}\n",
        encoding="utf-8",
    )
    with pytest.raises(ArtifactRegistryError) as exc1:
        reg.verify_product_lock(tmp_path)
    assert "framework version '99.99.99'" in str(exc1.value)

    # Test 2: Mismatched zero content hash
    lock_file.write_text(
        "schema_version: 3\n"
        "framework:\n"
        f"  version: {FW_VERSION}\n"
        "  source: deltafuse\n"
        "  content_hash: sha256:0000000000000000000000000000000000000000000000000000000000000000\n",
        encoding="utf-8",
    )
    with pytest.raises(ArtifactRegistryError) as exc2:
        reg.verify_product_lock(tmp_path)
    assert "framework content_hash" in str(exc2.value)


def test_aw38_verify_product_lock_rejects_missing_and_malformed_fields(tmp_path, monkeypatch):
    from deltafuse.core.artifact_registry import ArtifactRegistry, ArtifactRegistryError
    from deltafuse.core.assets import get_installed_lock_hash

    reg = ArtifactRegistry()
    lock_dir = tmp_path / ".deltafuse"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / "lock.yaml"

    # Missing framework.content_hash while retaining source
    lock_file.write_text(f"schema_version: 3\nframework:\n  version: {FW_VERSION}\n  source: deltafuse\n", encoding="utf-8")
    with pytest.raises(ArtifactRegistryError) as exc:
        reg.verify_product_lock(tmp_path)
    assert "framework.content_hash" in str(exc.value)

    # Missing framework.version
    lock_file.write_text(f"schema_version: 3\nframework:\n  source: deltafuse\n  content_hash: {get_installed_lock_hash()}\n", encoding="utf-8")
    with pytest.raises(ArtifactRegistryError) as exc:
        reg.verify_product_lock(tmp_path)
    assert "framework.version" in str(exc.value)

    # Missing framework.source
    lock_file.write_text(f"schema_version: 3\nframework:\n  version: {FW_VERSION}\n  content_hash: {get_installed_lock_hash()}\n", encoding="utf-8")
    with pytest.raises(ArtifactRegistryError) as exc:
        reg.verify_product_lock(tmp_path)
    assert "framework.source" in str(exc.value)

    # Malformed content_hash format
    lock_file.write_text(f"schema_version: 3\nframework:\n  version: {FW_VERSION}\n  source: deltafuse\n  content_hash: invalid_hash\n", encoding="utf-8")
    with pytest.raises(ArtifactRegistryError) as exc:
        reg.verify_product_lock(tmp_path)
    assert "invalid framework.content_hash format" in str(exc.value)

    # Unavailable executing asset identity
    lock_file.write_text(f"schema_version: 3\nframework:\n  version: {FW_VERSION}\n  source: deltafuse\n  content_hash: {get_installed_lock_hash()}\n", encoding="utf-8")
    monkeypatch.setattr("deltafuse.core.assets.get_executing_framework_identity", lambda: (FW_VERSION, set()))
    with pytest.raises(ArtifactRegistryError) as exc:
        reg.verify_product_lock(tmp_path)
    assert "unavailable" in str(exc.value)
