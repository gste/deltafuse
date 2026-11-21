"""Worker-facing frontmatter shapes: the skills' examples pass the schemas, and
schema errors name the whole expected shape.

q0 runs on 2026-09-21 spent most retries on frontmatter format: `spec-delta.md`
without `added` / `modified` / `removed` (the specify skill named them only as
upper-case body sections), tasks without `change` / `slice` or with
`kind: code`. An error names only the first failing rule, so the Worker fixed
one key per retry. 3.4 П10: the shape is the form - `next --json` hands it out before a write, the
Writer's refusal hands it back with the errors by field; a gate no longer parses a Worker's file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core.fsm import validate_change_package
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder


def _refused(change_dir: Path, kind: str, **envelope) -> dict:
    """The Writer's refusal: the kind's form with the errors by field (3.4 П10, section 2.7)."""
    from deltafuse.core.writer import Refused, write_artifact

    with pytest.raises(Refused) as refused:
        write_artifact(change_dir, kind, **envelope)
    return refused.value.form


def test_a_task_refusal_names_the_field_its_values_and_the_whole_form(tmp_path: Path, repo_root: Path):
    """3.4 П10: the shape is the form the Writer hands back with its refusal, not a gate's hint."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-801", title="Shape").step_intake().step_analyze()
    builder.step_specify()
    form = _refused(builder.change_dir, "task", fields={
        "slice": "system.core", "title": "Shape", "depends_on": [], "requirement_delta": "sideways",
        "spec_refs": ["docs/spec/core.md#REQ-01"], "allowed_paths": ["src/core.py"]}, body="x")
    (error,) = [e for e in form["errors"] if e["path"] == "/requirement_delta"]
    assert "one of: none, changes" in error["message"], error
    assert {"slice", "title", "spec_refs", "allowed_paths"} <= set(form["input"]["fields"]), form


def test_a_spec_delta_refusal_names_what_the_core_computes(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-802", title="Shape").step_intake().step_analyze()
    builder._core_advance("analyzed")
    form = _refused(builder.change_dir, "spec-delta", identity="system.core", fields={"added": []}, body="x")
    assert any(e["path"] == "/added" and "is not a field" in e["message"] for e in form["errors"]), form


def test_a_routing_refusal_names_the_claim_shape(tmp_path: Path, repo_root: Path):
    """q0 run M03 20260921T212331Z: `kind` in a routing claim, three times."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-803", title="Shape").step_intake()
    builder._core_advance("intake")
    form = _refused(builder.change_dir, "routing", fields={"claims": {
        "CR-001": {"primary_capability": "system.core", "kind": "feature"}}})
    (error,) = [e for e in form["errors"] if e["path"] == "/claims/CR-001/kind"]
    assert "primary_capability" in error["message"] and "related_capabilities" in error["message"], error


def test_a_hand_written_file_is_named_as_such_not_parsed(tmp_path: Path, repo_root: Path):
    """q0 run M03 20260921T212331Z: twelve refusals in a row on `summary: Backward compatible: ...`. 3.4 П10:
    a file of a Worker kind is the bytes its last write recorded; a hand-written one is named, not parsed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-804", title="Colon").step_intake().step_analyze()
    routing_file = builder.change_dir / "routing.yaml"
    routing_file.write_text(
        routing_file.read_text(encoding="utf-8").replace(
            "primary_capability: system.core", "primary_capability: Backward compatible: system.core"
        ),
        encoding="utf-8",
    )
    errors = validate_change_package(builder.change_dir)
    assert any("routing.yaml was written by hand" in e and "artifact write --kind routing" in e
               for e in errors), errors


@pytest.mark.parametrize("skill, gate", [("declare", "declared"), ("implement", "implemented")])
def test_per_task_skills_close_the_change_gate_only_when_next_says_so(repo_root: Path, skill: str, gate: str):
    """q0 run M01 20260921T232218Z: the skills said to close the gate at the
    end of every step, one task each; the gate covers all tasks, so each task
    but the last cost a refused gate call (T3). 3.4 П9: the skill names no gate
    call at all - `done` records the gate when every task holds."""
    text = (repo_root / "process" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert f"The `{gate}` gate covers every task of the Change: {skill} the task the Core names, then the next." in text
    assert "deltafuse advance" not in text and "deltafuse done" not in text


def test_the_step_skills_hold_no_writer_example(repo_root: Path):
    """3.4 П10 step 10: the form of `next --json` names the fields and their values; the skills keep the
    judgement and no JSON example that could drift from core/model.py."""
    for skill in ("intake", "analyze", "specify", "decompose"):
        text = (repo_root / "process" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
        assert "```json" not in text, skill
        assert "`form`" in text, skill
