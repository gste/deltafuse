"""Integration tests for status and Human Gate persistence and mutation locking (AW-13).

Validates atomic state transitions, locking under ProductMutationLock, protection against
nested status smuggling, receipt recovery, and duplicate Human Gate action rejection.
"""

from pathlib import Path
import pytest

from deltafuse.core.decide import apply_decision, DecideError
from deltafuse.core.installer import install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import done
from tests.fixtures.change_builder import MockChangeBuilder, flat_records


def _builder(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Status Locking Integration")




def test_a_gate_is_one_record_and_done_twice_records_it_once(tmp_path: Path, repo_root: Path):
    """3.4 П9 (section 3.6): a gate's record is the act's only write - no status follows it, so there
    is no crash window between the two to resume (`resume_incomplete` is gone). Asked again, `done`
    records nothing it already recorded."""
    b = _builder(tmp_path, repo_root, "CHG-132").step_intake().step_analyze()

    first, code = done(b.change_dir)
    assert code == 0 and first["recorded"] == ["gate analyzed"]
    again, _ = done(b.change_dir)
    assert "gate analyzed" not in again["recorded"]  # the next `done` is Specify's bit, not the gate again

    gates_recorded = [r["gate"] for r in flat_records(b.change_dir) if r["kind"] == "gate"]
    assert gates_recorded == ["intake", "analyzed"]
    assert fold(b.change_dir).chain_errors == []


def test_duplicated_human_gate_action_fails(tmp_path: Path, repo_root: Path):
    """Applying decide twice on an already accepted decision fails cleanly without receipt corruption."""
    b = _builder(tmp_path, repo_root, "CHG-133").step_intake()
    b._core_advance("intake")

    dec_file = tmp_path / "docs" / "decisions" / "DEC-0133-test.md"
    dec_file.parent.mkdir(parents=True, exist_ok=True)
    dec_content = "---\nid: DEC-0133\nchange: CHG-133\nstatus: proposed\n---\n\n# Decision 0133\n"
    dec_file.write_text(dec_content, encoding="utf-8")

    # First decide application: accepted
    res = apply_decision(b.change_dir, decision="DEC-0133", status="accepted", note="the answer")
    assert res["ok"] is True

    # Second decide application on already accepted decision: must fail
    with pytest.raises(DecideError) as exc_info:
        apply_decision(b.change_dir, decision="DEC-0133", status="accepted", note="the answer")
    assert "proposed" in str(exc_info.value).lower()
