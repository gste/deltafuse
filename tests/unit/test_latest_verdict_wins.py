"""Audit 2026-11, FL-2: the human's latest verdict on an artifact is the one that counts.

After `decide --gap` the Core set spec-delta.md back to `proposed`. A one-word hand edit to
`accepted` reproduced the bytes of the old acceptance, the old receipt matched them again, and
the `specified` gate closed with no new verdict over a changed docs/spec - with the Human Gate
password set, too: the check was "some receipt matches these bytes", not "the last word on this
file is that verdict".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from deltafuse.core.decide import apply_decision
from deltafuse.core.fsm import check_gate
from deltafuse.core.transitions import verdict_stands
from deltafuse.core.installer import install
from deltafuse.core.gates import Ctx, accepted_verdict
from deltafuse.core.protocol import done
from tests.fixtures.change_builder import MockChangeBuilder


def _accepted(repo: Path, delta: Path, cid: str) -> bool:
    return verdict_stands(
        delta.parent, verdict="spec", status="accepted", artifact_id=cid, rel=delta.relative_to(repo).as_posix(),
        artifact=delta,
    )


def test_an_acceptance_before_a_gap_reopen_is_not_replayed_by_restoring_its_bytes(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-710", title="Gap")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    change = builder.change_dir
    delta = change / "spec-delta.md"
    accepted_bytes = delta.read_bytes()
    assert _accepted(tmp_path, delta, "CHG-710")

    (change / "verification.md").write_text("# V\n\n- Outcome: spec-gap\n", encoding="utf-8")
    apply_decision(change, status="reopened", gap="spec-gap", note="REQ-01 lacks the banner text")
    # 3.4 П9: the reopen voids `analyzed` on, the acceptance with it - the fold, not the bytes.
    assert accepted_verdict(Ctx(change)) is None
    assert done(change)[1] == 0  # the gap pass
    builder.specify_slices()

    # The bytes the human accepted before the reopen, put back: still no standing verdict.
    delta.write_bytes(accepted_bytes)
    assert accepted_verdict(Ctx(change)) is None
    errors = check_gate(change, "specified")
    assert any("specified.verdict" in e for e in errors), errors

    # The human's own new verdict closes the gate.
    assert apply_decision(change, status="accepted", spec=True)["ok"]
    assert accepted_verdict(Ctx(change)) is not None
    assert _accepted(tmp_path, delta, "CHG-710")


def test_a_rejection_is_not_undone_by_restoring_the_accepted_bytes(tmp_path: Path, repo_root: Path):
    """The nearest bypass: the later verdict is a rejection, not a reopen."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-711", title="Reject").step_through_decompose()
    change = builder.change_dir
    delta = change / "spec-delta.md"
    accepted_bytes = delta.read_bytes()

    apply_decision(change, status="rejected", spec=True)
    delta.write_bytes(accepted_bytes)
    assert not _accepted(tmp_path, delta, "CHG-711")
    # 3.4 П4: the rejection returned the Change to Specify; the restored bytes bring no acceptance back, and
    # the human is asked again (the request's claim expects a new behaviour).
    from deltafuse.core import gates

    assert gates.fold(change).current == "specified"
    assert gates.accepted_verdict(gates.Ctx(change)) is None
    assert any("specified.verdict" in e for e in check_gate(change, "specified"))


def test_a_crlf_checkout_of_the_accepted_delta_still_counts(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-712", title="Eol").step_through_decompose()
    delta = builder.change_dir / "spec-delta.md"
    delta.write_bytes(delta.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert _accepted(tmp_path, delta, "CHG-712")
