"""The Worker kinds are defined once, in core/model.py (3.4 П10, step 2).

Their schemas in process/schemas/ are generated from the definition: a change of a kind regenerates
them with `DELTAFUSE_UPDATE_SCHEMAS=1` (then `python scripts/sync_assets.py`); review the diff - it is
the change of what the Writer and the gates accept. The schemas of the Core's own kinds (evidence,
coverage, capability, lock) stay hand-written: that is their one definition.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from deltafuse.core import model
from deltafuse.core.gates import GATES


@pytest.mark.parametrize("kind", sorted(model.KINDS))
def test_the_schema_file_is_the_generated_one(repo_root: Path, kind: str):
    path = repo_root / "process" / "schemas" / f"{kind}.schema.yaml"
    want = model.render_schema(kind)
    have = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""
    if os.environ.get("DELTAFUSE_UPDATE_SCHEMAS") == "1" and have != want:
        path.write_text(want, encoding="utf-8", newline="\n")
        have = want
    assert have == want, f"{path.name} differs from core/model.py; regenerate with DELTAFUSE_UPDATE_SCHEMAS=1"


def test_the_core_kinds_keep_their_hand_written_schemas(repo_root: Path):
    for kind in model.CORE_KINDS:
        text = (repo_root / "process" / "schemas" / f"{kind}.schema.yaml").read_text(encoding="utf-8")
        assert "Generated from" not in text, kind
        assert kind not in model.KINDS


def _fields(fields):
    for f in fields:
        yield f
        inner = getattr(f.type, "fields", None) or getattr(getattr(f.type, "value", None), "fields", None)
        if inner:
            yield from _fields(inner)


@pytest.mark.parametrize("kind", sorted(model.KINDS))
def test_every_field_has_a_type_an_owner_a_step_and_an_instruction(kind: str):
    spec = model.KINDS[kind]
    assert spec.until is None or spec.until in GATES, kind
    for f in _fields(spec.fields):
        assert isinstance(f.type, model.Type), (kind, f.name)
        assert f.owner in ("worker", "core"), (kind, f.name)
        assert f.instruction.strip(), (kind, f.name)
        assert f.until is None or f.until in GATES, (kind, f.name)


def test_every_worker_field_has_a_reader_in_the_core(repo_root: Path):
    """3.4 П10 step 5: a field the Worker writes is one the Core reads; the definition names where."""
    import ast

    for kind, spec in model.KINDS.items():
        for f in _fields(spec.fields):
            if f.owner != "worker":
                continue
            assert f.readers, f"{kind}.{f.name}: no reader - a field nobody reads is not asked of the Worker"
            for reader in f.readers:
                module, name = reader.split(":")
                source = (repo_root / "src" / "deltafuse" / module).read_text(encoding="utf-8")
                node = next((n for n in ast.walk(ast.parse(source))
                             if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name), None)
                assert node is not None, (kind, f.name, reader)
                assert f.name in ast.get_source_segment(source, node), (kind, f.name, reader)


MINIMAL = {
    "change": {"schema_version": 3, "id": "CHG-042", "title": "Fees"},
    "routing": {"change": "CHG-042", "claims": {"CR-001": {"primary_capability": "billing.fees"}}},
    "slice": {"id": "billing.fees", "change": "CHG-042", "claims": ["CR-001"]},
    "spec-delta": {"change": "CHG-042"},
    "task": {"id": "TASK-001", "change": "CHG-042", "slice": "billing.fees", "title": "Charge", "depends_on": [],
             "requirement_delta": "none", "spec_refs": ["docs/spec/fees.md#FEE-01"], "allowed_paths": ["src/fee.py"]},
    "decision": {"id": "DEC-0001", "title": "Where", "status": "proposed"},
}
# What 3.4 П10 took out (section 2.2): no reader read them, or the Core computes them (steps 5-7).
REMOVED = {
    "change": ("risk", "analysis", "framework", "status", "source", "deltas", "slices", "decisions", "tasks"),
    "routing": ("route",),
    "slice": ("title", "primary_capability", "related_capabilities", "policies", "depends_on", "context_budget",
              "status"),
    "spec-delta": ("slices", "status", "added", "modified", "removed"),  # step 8: the difference is computed
    "task": ("kind", "design_ref", "context_budget", "forbidden_paths", "status"),
    "decision": ("kind", "owner", "date", "affects", "supersedes", "superseded_by"),
}


@pytest.mark.parametrize("kind", sorted(REMOVED))
def test_a_minimal_artifact_passes_and_a_removed_field_is_refused(kind: str):
    assert model.schema_problems(kind, dict(MINIMAL[kind])) == []
    for name in REMOVED[kind]:
        found = model.schema_problems(kind, {**MINIMAL[kind], name: "x"})
        assert [p.path for p in found] == [f"/{name}"], (kind, name, found)


def test_the_generated_schemas_validate_as_draft_2020_12():
    import jsonschema

    for kind in model.KINDS:
        schema = yaml.safe_load(model.render_schema(kind))
        jsonschema.Draft202012Validator.check_schema(schema)


def test_where_a_kind_lies_is_defined_once():
    from deltafuse.core.leash import structural_kind
    from deltafuse.core.writeset import PHASE_CHANGE_FILES

    change = "docs/changes/CHG-001"
    for kind, spec in model.KINDS.items():
        ident = {"slice": "system.core", "task": "TASK-001", "decision": "DEC-0001"}.get(kind)
        rel = model.place_of(kind, ident)
        product_rel = rel if not spec.in_change else f"{change}/{rel}"
        assert model.kind_of_product_path(product_rel) == kind
        if kind != "change":
            assert structural_kind(product_rel) == kind
        place = rel if spec.in_change else rel.rsplit("/", 1)[1]
        assert model.place_error(kind, place) is None
        assert model.place_error(kind, "coverage.yaml") is not None
        if spec.in_change and spec.until:
            assert spec.glob() in PHASE_CHANGE_FILES[spec.until], kind
    assert structural_kind(f"{change}/coverage.yaml") is None
    assert structural_kind("docs/decisions/README.md") is None


def test_no_other_list_of_places_in_the_core(repo_root: Path):
    src = repo_root / "src" / "deltafuse"
    for path in src.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "_KIND_PLACE" not in text, path
        if path.name in ("leash.py", "writeset.py"):
            assert '"routing.yaml"' not in text and '"tasks/**"' not in text, path


@pytest.mark.parametrize("name", ["artifact-writer.md", "artifact-writer.ru.md"])
def test_the_contract_table_is_the_models(repo_root: Path, name: str):
    """3.4 П10 step 10: the Writer contract's table of kinds and fields is generated from core/model.py."""
    begin, end = "<!-- generated: kinds -->", "<!-- /generated -->"
    path = repo_root / "docs" / "contracts" / name
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    head, rest = text.split(begin, 1)
    body, tail = rest.split(end, 1)
    want = "\n" + model.render_fields_markdown()
    if os.environ.get("DELTAFUSE_UPDATE_DOCS") == "1" and body != want:
        path.write_text(head + begin + want + end + tail, encoding="utf-8", newline="\n")
        body = want
    assert body == want, f"{name}: the table differs from core/model.py; regenerate with DELTAFUSE_UPDATE_DOCS=1"
