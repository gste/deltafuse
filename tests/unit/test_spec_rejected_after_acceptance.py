"""Audit 2026-11, FL-6 (owner decision R8): rejecting an accepted specification does something.

`deltafuse decide <change> --spec --status rejected` on a Change past `specified` exited 0,
wrote the verdict and left the Change where it was: `next` went on to Declare and Implement,
the `converged` gate then refused for ever, and nothing could re-propose, re-accept or close.
The rejection now returns the Change to `analyzed`, as a rejected proposal always did.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder

SPEC = (
    "# Core Spec\n\n## REQ-01 Banner\n\nWHEN the system starts THE SYSTEM SHALL print a banner.\n\n"
    "## REQ-02 Exit\n\nThe system SHALL exit with 0.\n"
)
MOVED = "The edit after acceptance"


def _status(path: Path) -> str:
    if path.name == "change.yaml":
        return str(yaml.safe_load(path.read_text(encoding="utf-8")).get("status"))
    return str(parse_frontmatter(path.read_text(encoding="utf-8"))[0].get("status"))


def _specified(tmp_path: Path, repo_root: Path, cid: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(SPEC, encoding="utf-8")
    return MockChangeBuilder(tmp_path, change_id=cid, title="Text").step_intake().step_analyze().step_specify()


def _next(product: Path) -> dict:
    return next_payload(product)[0]


def _moved(errors: list[str]) -> bool:
    return any("changed after the human accepted it" in e and "docs/spec/core.md#REQ-01" in e for e in errors)


def _accept_again(builder: MockChangeBuilder) -> dict:
    """The Worker specifies each slice again (decision 4: the rejection voided its bits) - changing what the
    human returned (3.4 П5, `specified.changed`) - and the human accepts."""
    builder.rework("specify")
    builder.specify_slices()
    return apply_decision(builder.change_dir, status="accepted", spec=True)


def _rejection(change: Path) -> dict:
    act = [r for r in fold(change).verdicts if (r.get("act") or {}).get("subject") == "spec"][-1]["act"]
    return act


def test_rejecting_after_decompose_returns_the_change_to_analyzed(tmp_path: Path, repo_root: Path):
    builder = _specified(tmp_path, repo_root, "CHG-730").step_decompose()
    change = builder.change_dir

    result = return_change(change, to="specify", note="the specification is wrong")
    assert result["ok"] and result["change_status"] == "analyzed"
    # 3.4 П9: the verdict voids `specified` on - its gates, the slices' Specify bits, the acceptance;
    # no file is rewritten.
    state = fold(change)
    assert state.last_gate == "analyzed" and state.current == "specified"
    assert _rejection(change)["decision"] == "returned" and _rejection(change)["void_from"] == "specified"
    assert state.bit("specify", "system.core") is None
    assert not state.chain_errors
    # No gate ahead opens on the rejected specification: `specified` waits for the human again.
    assert any("specified.verdict" in e for e in check_gate(change, "specified"))
    selected = _next(tmp_path)
    assert (selected["step"], selected["requirement"]["id"]) == ("specify", "specified.slice")

    accepted = _accept_again(builder)
    assert accepted["ok"], accepted
    # The acceptance records `specified`; Decompose was voided too, so the Worker says `done` there.
    assert fold(change).last_gate == "specified"
    assert _next(tmp_path)["step"] == "decompose"
    _, code = done(change)
    assert code == 0 and fold(change).last_gate == "decomposed"
    assert _next(tmp_path)["step"] == "declare"


def test_rejecting_after_implement_takes_the_evidence_of_the_rejected_spec_along(tmp_path: Path, repo_root: Path):
    """The bypass the audit walked: reject at `implemented`, then go on to Verify."""
    builder = _specified(tmp_path, repo_root, "CHG-731").step_decompose().step_declare().step_implement()
    change = builder.change_dir
    (change / "verification.md").write_text("# V\n\n- Outcome: `converged`\n", encoding="utf-8")

    result = return_change(change, to="specify", note="the specification is wrong")
    assert result["change_status"] == "analyzed" and fold(change).current == "specified"
    # 3.4 П5: nothing is moved; the Green taken before the return no longer counts.
    from deltafuse.core.gates import Ctx

    assert not (change / "reopened").exists() and (change / "evidence" / "green" / "TASK-001.yaml").is_file()
    assert Ctx(change).record("green", "TASK-001") is None
    assert not fold(change).chain_errors
    assert _next(tmp_path)["step"] == "specify"

    assert _accept_again(builder)["ok"]
    # The Worker's `done` in Decompose: decomposed and declared hold on what is on disk (the Red
    # stands); implemented waits for a fresh Green.
    _, code = done(change)
    assert code == 0 and fold(change).last_gate == "declared"
    selected = _next(tmp_path)
    assert (selected["step"], selected["requirement"]["unit"]) == ("implement", "TASK-001")


def test_a_rejection_before_any_acceptance_still_only_records_the_verdict(tmp_path: Path, repo_root: Path):
    """The human can always say no once there is a specification to answer: before any acceptance
    the rejection is the verdict alone (void_from specified, nothing archived)."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-732", title="No").step_intake().step_analyze()
    change = builder.change_dir
    (change / "spec-delta.md").write_text(
        "---\nchange: CHG-732\nstatus: proposed\n---\n\n## system.core\n\nD.\n",
        encoding="utf-8",
    )
    builder._core_advance("analyzed")
    result = return_change(change, to="specify", note="the specification is wrong")
    assert result["ok"] and result["change_status"] == "analyzed"
    assert _rejection(change)["void_from"] == "specified" and not (change / "reopened").exists()
    assert not fold(change).chain_errors


def test_the_rejected_change_can_be_closed(tmp_path: Path, repo_root: Path):
    builder = _specified(tmp_path, repo_root, "CHG-733").step_decompose()
    change = builder.change_dir
    return_change(change, to="specify", note="the specification is wrong")
    closed = apply_decision(change, status="rejected", close=True, note="the specification was rejected")
    assert closed["change_status"] == "rejected" and not change.exists()


def test_the_human_accepts_the_new_text_by_answering_again(tmp_path: Path, repo_root: Path):
    """The way out the FL-13 refusal names: the human rejects, the Worker proposes, the human accepts."""
    builder = _specified(tmp_path, repo_root, "CHG-734")
    change = builder.change_dir
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(SPEC.replace("SHALL print a banner.", f"SHALL print a banner. {MOVED}."), encoding="utf-8")
    assert _moved(check_gate(change, "decomposed"))

    assert return_change(change, to="specify", note="the specification is wrong")["change_status"] == "analyzed"
    assert _accept_again(builder)["ok"]
    assert not any("changed after the human accepted it" in e for e in check_gate(change, "decomposed"))
