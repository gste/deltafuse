"""Audit 2026-11, FL-1: "did this Change touch the specification" is the Core's own diff.

A feature skipped the specification Human Gate: after Analyze the Worker set `intent: bugfix`
through the Artifact Writer, wrote no spec-delta.md, added the new requirement to `docs/spec/**`
itself, and the Change converged and archived with no Human Gate receipt at all. Both facts the
`decomposed` and `converged` gates read were the Worker's labels.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder

NEW_REQUIREMENT = "\n## REQ-02\n\nWHEN the system starts THE SYSTEM SHALL print a banner.\n"


def _analyzed(tmp_path: Path, repo_root: Path, *, intent: str, cid: str = "CHG-701",
              claim_kind: str = "expectation") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Walk").step_intake(
        intent=intent, claim_kind=claim_kind).step_analyze()
    builder._core_advance("analyzed")
    return builder


def _tasks_without_advance(builder: MockChangeBuilder) -> None:
    advance, builder._core_advance = builder._core_advance, lambda gate, **kw: None
    try:
        builder.step_decompose()
    finally:
        builder._core_advance = advance


def _write_change(tmp_path: Path, builder: MockChangeBuilder, fields: dict) -> int:
    source = tmp_path / "change-input.json"
    source.write_text(json.dumps({"identity": builder.change_id, "fields": fields}), encoding="utf-8")
    return main(["artifact", "write", "--kind", "change", "--change", str(builder.change_dir), "--input", str(source)])


def test_the_writer_takes_intent_until_analyze_closes(tmp_path: Path, repo_root: Path, capsys):
    """3.4 П9, decision 6: `intent` is the Writer's (`new --intent` set it). 3.4 П4: a label for people, written
    until `analyzed` like the title and the route; no gate reads it."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-701", title="Walk").step_intake(intent="feature")
    assert _write_change(tmp_path, builder, {"intent": "bugfix"}) == 0
    builder.step_analyze()  # Intake closes: the label may still be corrected
    assert _write_change(tmp_path, builder, {"intent": "refactor"}) == 0
    capsys.readouterr()
    builder._core_advance("analyzed")
    assert _write_change(tmp_path, builder, {"intent": "feature"}) != 0
    assert "intent is fixed when Analyze closes" in capsys.readouterr().err
    assert yaml.safe_load((builder.change_dir / "change.yaml").read_text(encoding="utf-8"))["intent"] == "refactor"


def test_a_relabel_changes_nothing_the_difference_decides(tmp_path: Path, repo_root: Path):
    """The same relabel by hand: 3.4 П4 - no gate reads `intent`, so it has nothing to be refused for; the
    Change's difference to the specification still needs the human's verdict."""
    builder = _analyzed(tmp_path, repo_root, intent="feature")
    builder._update_change_yaml({"intent": "bugfix"})
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + NEW_REQUIREMENT, encoding="utf-8")
    _tasks_without_advance(builder)

    errors = check_gate(builder.change_dir, "decomposed")
    assert any("docs/spec/core.md#REQ-02 (added)" in e and "no human accepted it" in e for e in errors), errors
    done(builder.change_dir)
    assert fold(builder.change_dir).held.get("decomposed") is None
    # `next` does not offer the bugfix shortcut either.
    assert next_payload(tmp_path)[0]["step"] == "specify"


def test_a_bugfix_that_adds_a_requirement_does_not_skip_specify(tmp_path: Path, repo_root: Path):
    """The reproduction with an honest label: `bugfix` from Intake on, no spec-delta.md, and the
    requirement written straight into docs/spec."""
    builder = _analyzed(tmp_path, repo_root, intent="bugfix", claim_kind="constraint")
    # 3.4 П4: Specify is a step of every Change - a slice whose requirements stand says `done`.
    first = next_payload(tmp_path)[0]
    assert first["gate"] == "specified" and first["requirement"]["id"] == "specified.slice"
    assert "write nothing and say `done`" in first["instruction"]
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + NEW_REQUIREMENT, encoding="utf-8")
    _tasks_without_advance(builder)

    errors = check_gate(builder.change_dir, "decomposed")
    assert any("docs/spec/** changed since this Change was opened" in e and "docs/spec/core.md#REQ-02 (added)" in e for e in errors), errors
    after = next_payload(tmp_path)[0]
    assert after["step"] == "specify" and after["requirement"]["id"] == "specified.slice"  # Specify is needed
    data, _ = done(builder.change_dir)
    assert not [r for r in data["recorded"] if r.startswith("gate")]  # neither `specified` skipped nor `decomposed`


def test_a_specification_edit_in_analyze_is_still_seen(tmp_path: Path, repo_root: Path):
    """The nearest bypass of a snapshot taken at `analyzed`: edit before that gate. The Core's
    record is the intake gate's."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-702", title="Walk").step_intake(intent="bugfix").step_analyze()
    (tmp_path / "docs" / "spec" / "extra.md").write_text("# Extra\n\n## REQ-90\n\nNew.\n", encoding="utf-8")
    assert done(builder.change_dir)[0]["recorded"] == ["gate analyzed"]  # Specify is needed now
    _tasks_without_advance(builder)
    errors = check_gate(builder.change_dir, "decomposed")
    assert any("docs/spec/extra.md (added)" in e for e in errors), errors


def test_a_specification_edit_after_decompose_stops_every_later_gate(tmp_path: Path, repo_root: Path):
    """The other bypass: pass Specify honestly without the human, then write the requirement during
    Implement."""
    builder = _analyzed(tmp_path, repo_root, intent="bugfix", cid="CHG-703", claim_kind="constraint")
    _tasks_without_advance(builder)
    data, _ = done(builder.change_dir)  # Specify's `done`, `specified` with no verdict, the baseline, `decomposed`
    assert data["recorded"] == ["done specify system.core", "gate specified", "run decomposed.baseline",
                                "gate decomposed"], data
    assert fold(builder.change_dir).spec_verdict() is None
    builder.step_declare()
    assert not any("docs/spec" in e for e in check_gate(builder.change_dir, "declared"))

    spec = tmp_path / "docs" / "spec" / "core.md"
    original = spec.read_bytes()
    spec.write_text(spec.read_text(encoding="utf-8") + NEW_REQUIREMENT, encoding="utf-8")
    for gate in ("declared", "implemented", "converged"):
        errors = check_gate(builder.change_dir, gate)
        assert any("docs/spec/** changed since this Change was opened" in e for e in errors), (gate, errors)

    # A checkout that only changed line endings did not change the specification.
    spec.write_bytes(original.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert not any("docs/spec/** changed" in e for e in check_gate(builder.change_dir, "declared"))


def test_intent_is_set_when_the_change_is_opened_and_no_gate_records_it(
    tmp_path: Path, repo_root: Path, capsys
):
    """3.4 П9 (decision 6): `new --intent`; `state --intent` is gone. 3.4 П4: it is a label for people - the
    intake gate no longer copies it, and the board's card shows it."""
    install(target_dir=tmp_path, framework_root=repo_root)
    assert main(["new", str(tmp_path), "--title", "Bug", "--intent", "bugfix", "--json"]) == 0
    change = Path(json.loads(capsys.readouterr().out)["path"])
    assert yaml.safe_load((change / "change.yaml").read_text(encoding="utf-8"))["intent"] == "bugfix"
    with pytest.raises(SystemExit):
        main(["new", str(tmp_path), "--title", "Sideways", "--intent", "sideways"])
    capsys.readouterr()

    from deltafuse.core.writer import write_artifact

    write_artifact(change, "request", fields={"claims": [{"kind": "observation", "text": "It crashes."}]})
    data, code = done(change)
    assert code == 0 and data["recorded"][:2] == ["done intake", "gate intake"], data
    record = fold(change).held["intake"]
    from deltafuse.core.manifest import load

    assert "intent" not in record["act"]
    assert "docs/spec/_capabilities.yaml" in load(change, record["tree"]["spec"])
    from deltafuse.core.board import build_board_snapshot

    card = next(c for c in build_board_snapshot(tmp_path)["changes"] if c["id"] == change.name)
    assert card["intent"] == "bugfix"
