"""3.4 П10 step 8 (section 2.4, owner's decision 2): the difference a Change makes to the specification is
computed by the Core against the sections its `intake` gate recorded, not listed by the Worker.

- the intake record's tree carries `anchors`: `<file>#<anchor>` -> the digest of the section's text, and
  `<file>` -> the text outside its anchored sections;
- the human's allowance of a specification file is that file's base from then on;
- another Change's standing accepted specification is not this Change's difference;
- spec-delta.md is prose, one `## <capability>` section per slice, each write replacing its own section;
- the spec verdict records the difference (`act.delta`); a section that moves after it stops every later gate
  (R3), and a rejected specification proposed again is accepted on its new difference.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core import gates, spec_acceptance
from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.receipts import latest_decide, records
from deltafuse.core.writer import Refused, write_artifact
from tests.fixtures.change_builder import MockChangeBuilder

SPEC = "# Core Spec\n\nIntro.\n\n## REQ-01 Banner\n\nTHE SYSTEM SHALL print a banner.\n"


def _product(tmp_path: Path, repo_root: Path) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(SPEC, encoding="utf-8")
    return spec


def _analyzed(tmp_path: Path, repo_root: Path, cid: str = "CHG-800", slices: list[str] | None = None,
              intent: str = "feature") -> MockChangeBuilder:
    _product(tmp_path, repo_root)
    claims = [f"CR-00{n}" for n in range(1, len(slices or [None]) + 1)]
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Diff").step_intake(claims, intent=intent)
    builder.step_analyze(slices)
    builder._core_advance("analyzed")
    return builder


def _diff(builder: MockChangeBuilder) -> dict[str, str]:
    found = spec_acceptance.how(builder.change_dir, spec_acceptance.difference(builder.change_dir) or {})
    return found


def _spec(tmp_path: Path) -> Path:
    return tmp_path / "docs" / "spec" / "core.md"


def test_the_first_write_record_holds_the_sections_and_the_difference_is_computed(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root)
    opened = spec_acceptance.base_record(builder.change_dir)
    assert opened is not None and opened["seq"] == 1 and isinstance(opened["tree"].get("anchors"), str), opened
    assert "anchors" not in gates.fold(builder.change_dir).held["intake"]["tree"]  # 3.4 П4: the base is `new`'s
    assert spec_acceptance.difference(builder.change_dir) == {}

    spec = _spec(tmp_path)
    spec.write_text(SPEC.replace("a banner.", "a banner of one line.") + "\n## REQ-02 Exit\n\nIt SHALL exit 0.\n",
                    encoding="utf-8")
    (tmp_path / "docs" / "spec" / "notes.md").write_text("No anchors here.\n", encoding="utf-8")
    assert _diff(builder) == {"docs/spec/core.md#REQ-01": "modified", "docs/spec/core.md#REQ-02": "added",
                              "docs/spec/notes.md": "added"}
    # Text outside every anchored section is the file's own entry; a CRLF checkout is the same text.
    spec.write_bytes(SPEC.replace("Intro.", "Introduction.").replace("\n", "\r\n").encode("utf-8"))
    assert _diff(builder) == {"docs/spec/core.md": "modified", "docs/spec/notes.md": "added"}
    spec.write_text(SPEC.replace("## REQ-01 Banner\n\nTHE SYSTEM SHALL print a banner.\n", ""), encoding="utf-8")
    assert _diff(builder)["docs/spec/core.md#REQ-01"] == "removed"
    # The catalogue is not the specification's text: its entries have records of their own.
    catalog = tmp_path / "docs" / "spec" / "_capabilities.yaml"
    catalog.write_text(catalog.read_text(encoding="utf-8") + "# a comment\n", encoding="utf-8")
    assert not any(ref.startswith("docs/spec/_capabilities.yaml") for ref in _diff(builder))


def test_the_humans_allowance_of_a_specification_file_is_not_the_changes_difference(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root)
    spec = _spec(tmp_path)
    spec.write_text(SPEC + "\n## REQ-03 Help\n\nIt SHALL print help.\n", encoding="utf-8")
    assert "docs/spec/core.md#REQ-03" in _diff(builder)
    apply_decision(tmp_path, allow=["docs/spec/core.md"], note="the human's own edit")
    assert _diff(builder) == {}
    # What the Change writes after the allowance is its own again.
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-04 Quiet\n\nIt SHALL be quiet.\n", encoding="utf-8")
    assert _diff(builder) == {"docs/spec/core.md#REQ-04": "added"}


def test_another_changes_accepted_section_is_not_this_changes_difference(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root, "CHG-801")
    other = MockChangeBuilder(tmp_path, change_id="CHG-802", title="Other").step_intake().step_analyze()
    other._core_advance("analyzed")
    spec = _spec(tmp_path)
    spec.write_text(SPEC + "\n## REQ-05 Log\n\nIt SHALL log.\n", encoding="utf-8")
    write_artifact(other.change_dir, "spec-delta", identity="system.core", body="Adds REQ-05.")
    other.specify_slices()
    assert check_gate(other.change_dir, "specified", human=False) == []
    apply_decision(other.change_dir, status="accepted", spec=True)
    accepted = latest_decide(records(other.change_dir), "docs/changes/CHG-802/spec-delta.md")["act"]
    assert list(accepted["delta"]) == ["docs/spec/core.md#REQ-05"], accepted
    assert spec_acceptance.difference(builder.change_dir) == {}  # CHG-802's, not CHG-801's
    spec.write_text(SPEC + "\n## REQ-05 Log\n\nIt SHALL log twice.\n", encoding="utf-8")
    assert _diff(builder) == {"docs/spec/core.md#REQ-05": "added"}  # not the text the human accepted for CHG-802


def test_spec_delta_is_prose_one_section_per_slice(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root, slices=["system.core", "system.extra"])
    write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="Core changes.")
    write_artifact(builder.change_dir, "spec-delta", identity="system.extra", body="## system.extra\n\nExtra changes.")
    write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="Core changes, again.")
    text = (builder.change_dir / "spec-delta.md").read_text(encoding="utf-8")
    assert text.index("## system.core") < text.index("## system.extra"), text
    assert "Core changes, again." in text and "Core changes." not in text and "Extra changes." in text, text
    assert "added:" not in text and "modified:" not in text
    with pytest.raises(Refused, match="system.nothing"):
        write_artifact(builder.change_dir, "spec-delta", identity="system.nothing", body="x")
    with pytest.raises(Refused, match="/body"):
        write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="  ")
    with pytest.raises(Refused, match="added"):
        write_artifact(builder.change_dir, "spec-delta", identity="system.core", fields={"added": []}, body="x")


def test_specified_delta_judges_the_computed_difference(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root, slices=["system.core", "system.extra"])
    builder.specify_slices()
    spec = _spec(tmp_path)
    spec.write_text(SPEC + "\n## REQ-02 Exit\n\nIt SHALL exit 0.\n", encoding="utf-8")
    other = tmp_path / "docs" / "spec" / "other.md"
    other.write_text("# Other\n\n## OTH-01\n\nOther.\n", encoding="utf-8")
    write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="Adds REQ-02.")
    errors = check_gate(builder.change_dir, "specified", human=False)
    assert any("docs/spec/other.md" in e and "outside the specification files" in e for e in errors), errors
    assert any("no prose for system.extra" in e for e in errors), errors
    other.unlink()
    write_artifact(builder.change_dir, "spec-delta", identity="system.extra", body="Nothing of its own.")
    assert check_gate(builder.change_dir, "specified", human=False) == []
    assert "converged.delta_disk" not in [r.id for r in gates.requirements()]


def test_the_verdict_records_the_difference_and_a_moved_section_stops_the_later_gates(tmp_path: Path,
                                                                                      repo_root: Path):
    builder = _analyzed(tmp_path, repo_root)
    builder.specify_slices()
    spec = _spec(tmp_path)
    spec.write_text(SPEC + "\n## REQ-02 Exit\n\nIt SHALL exit 0.\n", encoding="utf-8")
    write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="Adds REQ-02.")
    apply_decision(builder.change_dir, status="accepted", spec=True)
    rel = "docs/changes/CHG-800/spec-delta.md"
    act = latest_decide(records(builder.change_dir), rel)["act"]
    assert act["delta"] == {"docs/spec/core.md#REQ-02": spec_acceptance.section_digest(tmp_path,
                                                                                         "docs/spec/core.md#REQ-02")}
    assert gates.fold(builder.change_dir).held.get("specified") is not None
    builder.step_decompose()
    assert not any("changed after the human accepted it" in e for e in check_gate(builder.change_dir, "declared"))

    # R3: the accepted text rewritten; a new requirement slipped in beside it.
    spec.write_text(SPEC + "\n## REQ-02 Exit\n\nIt SHALL exit 0 or 3.\n", encoding="utf-8")
    assert any("changed after the human accepted it" in e and "REQ-02" in e
               for e in check_gate(builder.change_dir, "declared"))
    spec.write_text(SPEC + "\n## REQ-02 Exit\n\nIt SHALL exit 0.\n\n## REQ-09 New\n\nIt SHALL.\n", encoding="utf-8")
    assert any("changed after the human accepted it" in e and "REQ-09" in e
               for e in check_gate(builder.change_dir, "declared"))

    # Rejected, specified again, accepted on the new difference.
    return_change(builder.change_dir, to="specify", note="the specification is wrong")
    assert gates.fold(builder.change_dir).held.get("specified") is None
    builder.specify_slices()
    write_artifact(builder.change_dir, "spec-delta", identity="system.core", body="Adds REQ-02 and REQ-09.")
    apply_decision(builder.change_dir, status="accepted", spec=True)
    act = latest_decide(records(builder.change_dir), rel)["act"]
    assert sorted(act["delta"]) == ["docs/spec/core.md#REQ-02", "docs/spec/core.md#REQ-09"], act
    assert gates.fold(builder.change_dir).held.get("specified") is not None

    # The human's own edit of an accepted file, allowed after the verdict, is the human's word on it; an
    # edit after the allowance is not.
    spec.write_text(spec.read_text(encoding="utf-8").replace("It SHALL.", "It SHALL, says the human."),
                    encoding="utf-8")
    assert any("changed after the human accepted it" in e for e in check_gate(builder.change_dir, "decomposed"))
    apply_decision(tmp_path, allow=["docs/spec/core.md"], note="the human's own wording")
    assert not any("changed after the human accepted it" in e for e in check_gate(builder.change_dir, "decomposed"))
    spec.write_text(spec.read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8")
    assert any("changed after the human accepted it" in e for e in check_gate(builder.change_dir, "decomposed"))


def test_the_human_is_asked_on_specify_by_the_difference_and_the_claims(tmp_path: Path, repo_root: Path):
    """3.4 П4 (question 1 with the lead's amendment): not by the label - a non-empty difference, or an
    empty one while a claim expects a new behaviour."""
    builder = _analyzed(tmp_path, repo_root, intent="bugfix")  # the builder's claim is an expectation
    assert gates.spec_verdict_needed(gates.Ctx(builder.change_dir))
    request = builder.change_dir / "request.md"
    request.write_text(request.read_text(encoding="utf-8").replace("kind: expectation", "kind: constraint"),
                       encoding="utf-8")
    assert not gates.spec_verdict_needed(gates.Ctx(builder.change_dir))
    spec = _spec(tmp_path)
    spec.write_text(SPEC.replace("a banner.", "a banner, in red."), encoding="utf-8")
    assert gates.spec_verdict_needed(gates.Ctx(builder.change_dir))
    spec.write_text(SPEC, encoding="utf-8")
    assert not gates.spec_verdict_needed(gates.Ctx(builder.change_dir))
