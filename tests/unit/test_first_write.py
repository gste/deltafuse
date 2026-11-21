"""SK-001: first-write Intake / Analyze / Decompose matches the templates and named synonyms."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.schemas import SchemaRegistry


CHANGE_ID = "CHG-001-first-write"


def _rewrite_ids(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_file() and path.suffix in {".yaml", ".md"}:
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("CHG-000-example", CHANGE_ID), encoding="utf-8")


def _lock_hash(product: Path) -> str:
    lock = yaml.safe_load((product / ".deltafuse" / "lock.yaml").read_text(encoding="utf-8"))
    return lock["framework"]["content_hash"]


def _stamp_hash(change_yaml: Path, content_hash: str) -> dict:
    raw = change_yaml.read_text(encoding="utf-8")
    raw = raw.replace(
        "sha256:0000000000000000000000000000000000000000000000000000000000000000",
        content_hash,
    )
    change_yaml.write_text(raw, encoding="utf-8")
    data = yaml.safe_load(raw)
    assert isinstance(data, dict)
    return data


def _write_yaml(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _intake_package(tmp_path: Path, repo_root: Path, templates_dir: Path) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    dest = tmp_path / "docs" / "changes" / CHANGE_ID
    dest.mkdir(parents=True)
    shutil.copy(templates_dir / "change" / "change.yaml", dest / "change.yaml")
    shutil.copy(templates_dir / "change" / "request.md", dest / "request.md")
    _stamp_hash(dest / "change.yaml", _lock_hash(tmp_path))
    _rewrite_ids(dest)
    return dest


def _analyze_package(tmp_path: Path, repo_root: Path, templates_dir: Path) -> Path:
    dest = _intake_package(tmp_path, repo_root, templates_dir)
    shutil.copy(templates_dir / "change" / "routing.yaml", dest / "routing.yaml")
    slices = dest / "slices"
    slices.mkdir()
    shutil.copy(templates_dir / "change" / "slices" / "system.core.md", slices / "system.core.md")
    shutil.copy(templates_dir / "change" / "coverage.yaml", dest / "coverage.yaml")
    data = yaml.safe_load((dest / "change.yaml").read_text(encoding="utf-8"))
    data["analysis"] = {"routing": "routing.yaml", "summary": None}
    data["slices"] = [{"id": "system.core", "file": "slices/system.core.md"}]
    # These packages go from analyzed straight to Decompose, which only a bugfix does: every
    # gate from `decomposed` on asks any other intent for its accepted specification (FL-1).
    data["intent"] = "bugfix"
    _write_yaml(dest / "change.yaml", data)
    _rewrite_ids(dest)
    _core_advance(tmp_path, dest, "intake")
    _core_advance(tmp_path, dest, "analyzed")
    return dest


def _core_advance(root: Path, dest: Path, gate: str) -> None:
    """Record a gate as `deltafuse done` does (3.4 П9): a `gate` record with the manifest tree; the
    bugfix's Specify is recorded `skipped` on the way to `decomposed`."""
    from deltafuse.core import gates, manifest
    from deltafuse.core.receipts import append

    data = yaml.safe_load((dest / "change.yaml").read_text(encoding="utf-8"))
    for name in (["specified"] if gate == "decomposed" and gates.fold(dest).held.get("specified") is None else []) + [gate]:
        act = {"gate": name, "held": [r.id for r in gates.TABLE[name]]}
        if name == "intake":
            # Intake's own facts: the intent every later gate reads (audit 2026-11, FL-1).
            act["intent"] = data.get("intent")
        if name == "specified":
            act["skipped"] = True
        append(dest, change=str(data["id"]), kind="gate", act=act, tree=manifest.record_tree(root, dest))


def _decompose_package(tmp_path: Path, repo_root: Path, templates_dir: Path) -> Path:
    dest = _analyze_package(tmp_path, repo_root, templates_dir)
    tasks = dest / "tasks"
    tasks.mkdir()
    shutil.copy(
        templates_dir / "change" / "tasks" / "TASK-001-template.md",
        tasks / "TASK-001.md",
    )
    data = yaml.safe_load((dest / "change.yaml").read_text(encoding="utf-8"))
    data["tasks"] = ["TASK-001"]
    _write_yaml(dest / "change.yaml", data)
    _rewrite_ids(dest)
    _core_advance(tmp_path, dest, "decomposed")
    return dest


def test_routing_capability_synonym_names_primary(registry: SchemaRegistry):
    errors = registry.validate(
        "routing",
        {
            "change": "CHG-001",
            "claims": {"CR-001": {"capability": "system.core"}},
        },
    )
    blob = "\n".join(errors)
    assert "capability" in blob
    assert "primary_capability" in blob


def _refusal(tmp_path: Path, repo_root: Path, kind: str, **envelope) -> str:
    """3.4 П10 step 10: the synonym hints went from the schemas; the Writer's refusal is the kind's form -
    its keys and the claims the request has - with the errors by field."""
    import json

    import pytest

    from deltafuse.core.writer import Refused, write_artifact
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-001", title="First write").step_intake()
    builder._core_advance("intake")
    if kind == "slice":
        write_artifact(builder.change_dir, "routing", fields={"claims": {
            "CR-001": {"primary_capability": "system.core"}}})
    with pytest.raises(Refused) as refused:
        write_artifact(builder.change_dir, kind, **envelope)
    return str(refused.value) + "\n" + json.dumps(refused.value.form)


def test_short_claim_id_names_cr001(tmp_path: Path, repo_root: Path):
    blob = _refusal(tmp_path, repo_root, "routing",
                    fields={"claims": {"CR-01": {"primary_capability": "system.core"}}})
    assert "CR-01" in blob
    assert "CR-001" in blob  # the form keys the routing by the request's claims


def test_slice_short_claim_names_cr001(tmp_path: Path, repo_root: Path):
    blob = _refusal(tmp_path, repo_root, "slice", identity="system.core", fields={"claims": ["CR-01"]})
    assert "/claims" in blob and "the Core's" in blob  # a slice's claims are the routing's
    assert "CR-001" in blob  # the form names the claims the routing gives the slice
