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


def test_the_generated_schemas_validate_as_draft_2020_12():
    import jsonschema

    for kind in model.KINDS:
        schema = yaml.safe_load(model.render_schema(kind))
        jsonschema.Draft202012Validator.check_schema(schema)


def test_where_a_kind_lies_is_defined_once():
    from deltafuse.core.artifacts import kind_place_error
    from deltafuse.core.leash import structural_kind
    from deltafuse.core.writeset import PHASE_CHANGE_FILES

    change = "docs/changes/CHG-001"
    for kind, spec in model.KINDS.items():
        ident = {"slice": "SLICE-01", "task": "TASK-001", "decision": "DEC-0001"}.get(kind)
        rel = model.place_of(kind, ident)
        product_rel = rel if not spec.in_change else f"{change}/{rel}"
        assert model.kind_of_product_path(product_rel) == kind
        if kind != "change":
            assert structural_kind(product_rel) == kind
        place = rel if spec.in_change else rel.rsplit("/", 1)[1]
        assert kind_place_error(kind, place) is None
        assert kind_place_error(kind, "coverage.yaml") is not None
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
