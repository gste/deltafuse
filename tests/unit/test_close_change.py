"""df-gates #6: a Change closes without converging only by the human's recorded verdict.

No command wrote `rejected`, `duplicate`, `superseded` or `not-reproduced`: they were set by hand
in change.yaml, `archive` moved such a package with no check, and the `init --force` guard counted
it as closed. docs/state-machine.md asks a rationale, the other Change, or the proof of
not-reproduced; `deltafuse decide <change-dir> --close --status <status> --note "<why>"` records
them, and the archive, the upgrade guard and `next` take nothing else (3.4 П9: they read the
records, never a status).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core import gate_password
from deltafuse.core.archiver import ArchivalError, archive_change
from deltafuse.core.decide import DecideError, apply_decision
from deltafuse.core.installer import _active_change_ids, install
from deltafuse.core.gates import fold
from deltafuse.core.protocol import selections
from tests.fixtures.change_builder import MockChangeBuilder


def _closed_as(root: Path, change_id: str) -> str | None:
    """The status the human closed the Change with, read from its archived journal (3.4 П9:
    closing moves it to docs/archive/changes/); None while it is open."""
    from deltafuse.core.gates import fold

    found = list((root / "docs" / "archive" / "changes").glob(f"*-{change_id}"))
    if not found:
        return None
    state = fold(found[0])
    assert state.archived is not None and not state.chain_errors
    return ((state.closed or {}).get("act") or {}).get("status")


def _queue(root: Path) -> tuple[list, list]:
    found = selections(root)
    return [s for s in found if s.owner == "worker"], [s for s in found if s.owner == "human"]


def _set_status(change: Path, status: str) -> None:
    cfile = change / "change.yaml"
    data = yaml.safe_load(cfile.read_text(encoding="utf-8"))
    data["status"] = status
    cfile.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _analyzing(tmp_path: Path, repo_root: Path, change_id: str = "CHG-401") -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id=change_id).step_intake().step_analyze().change_dir


def test_a_hand_set_terminal_status_neither_archives_nor_lifts_the_upgrade_guard(tmp_path: Path, repo_root: Path):
    change = _analyzing(tmp_path, repo_root)
    _set_status(change, "not-reproduced")

    assert fold(change).closed is None  # the status is no record
    # 3.4 П9: the archive reads the records, not the status - no `converged` gate, no close verdict.
    with pytest.raises(ArchivalError, match="converged` gate is not recorded"):
        archive_change(change)
    assert change.is_dir()
    assert _active_change_ids(tmp_path) == ["CHG-401"]
    # 3.4 П9: `next` reads the Change from its records - a hand-set status closes nothing, and the
    # Change goes on where its last gate left it.
    ready, blocked = _queue(tmp_path)
    assert not blocked and ready[0].ctx.change_id == "CHG-401" and ready[0].gate == "analyzed"


def test_the_human_closes_a_change_and_it_archives(tmp_path: Path, repo_root: Path):
    change = _analyzing(tmp_path, repo_root)

    result = apply_decision(change, status="rejected", close=True, note="Out of scope for the deposit service")
    assert result["ok"] and result["change_status"] == "rejected" and result["human_check"] == "none"
    # 3.4 П9 (decision 1): the verdict closes and archives the Change in one act; no status is
    # written, so there is no change.yaml status left to edit after the verdict.
    assert not change.exists() and _closed_as(tmp_path, "CHG-401") == "rejected"
    assert _active_change_ids(tmp_path) == []
    ready, blocked = _queue(tmp_path)
    assert not blocked and not any(sel.ctx.change_id == "CHG-401" for sel in ready)


def test_closing_needs_what_the_state_machine_asks(tmp_path: Path, repo_root: Path):
    change = _analyzing(tmp_path, repo_root)
    with pytest.raises(DecideError, match="rationale"):
        apply_decision(change, status="rejected", close=True)
    with pytest.raises(DecideError, match="other Change"):
        apply_decision(change, status="duplicate", close=True, note="same as the other one")
    with pytest.raises(DecideError, match="other Change"):
        apply_decision(change, status="superseded", close=True, note="CHG-401 itself")
    with pytest.raises(DecideError, match="--close takes"):
        apply_decision(change, status="accepted", close=True, note="x")
    assert change.is_dir() and _closed_as(tmp_path, "CHG-401") is None

    assert apply_decision(change, status="duplicate", close=True, note="Duplicate of CHG-007")["ok"]
    assert _closed_as(tmp_path, "CHG-401") == "duplicate"


def test_the_human_closes_an_analyzed_change(tmp_path: Path, repo_root: Path):
    """Owner, 2026-11-16: a Change whose specification the human rejected is back at `analyzed`
    and must be closable; the table allowed rejected/duplicate/superseded only before it."""
    for status, note in (
        ("rejected", "Spec rejected: out of scope"),
        ("duplicate", "Duplicate of CHG-007"),
        ("superseded", "Superseded by CHG-009"),
    ):
        root = tmp_path / status
        root.mkdir()
        builder = MockChangeBuilder(root, change_id="CHG-404")
        install(target_dir=root, framework_root=repo_root)
        change = builder.step_intake().step_analyze().change_dir
        builder._core_advance("analyzed")
        assert fold(change).last_gate == "analyzed"
        assert apply_decision(change, status=status, close=True, note=note)["ok"]
        assert _closed_as(root, "CHG-404") == status
    with pytest.raises(DecideError, match="cannot be closed as 'not-reproduced'"):
        root = tmp_path / "nr"
        root.mkdir()
        install(target_dir=root, framework_root=repo_root)
        builder = MockChangeBuilder(root, change_id="CHG-405")
        change = builder.step_intake().step_analyze().change_dir
        builder._core_advance("analyzed")
        apply_decision(change, status="not-reproduced", close=True, note="no defect")


def test_not_reproduced_from_declare_needs_a_red_that_did_not_fail(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-402").step_through_decompose()
    change = builder.change_dir
    with pytest.raises(DecideError, match="no Red record"):
        apply_decision(change, status="not-reproduced", close=True, note="the defect does not show")
    builder.step_declare()
    red = change / "evidence" / "red" / "TASK-001.yaml"
    data = yaml.safe_load(red.read_text(encoding="utf-8"))
    data["result"] = "already-green"
    red.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert apply_decision(change, status="not-reproduced", close=True, note="Red passes on unchanged code")["ok"]
    assert _closed_as(tmp_path, "CHG-402") == "not-reproduced"


def test_a_verify_verdict_not_reproduced_halts_for_the_human(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-403").step_through_decompose().step_declare().step_implement()
    change = builder.change_dir
    with pytest.raises(DecideError, match="Outcome: not-reproduced"):
        apply_decision(change, status="not-reproduced", close=True, note="no-op")
    (change / "verification.md").write_text("# V\n\n- Outcome: not-reproduced\n", encoding="utf-8")
    from tests.unit.test_gap_reopen import _halt_commands, verification_run

    verification_run(builder)  # the gate table reads the run before the verdict (3.4 П9)
    ready, blocked = _queue(tmp_path)
    assert not ready and "not-reproduced" in blocked[0].instruction()
    assert any("--close --status not-reproduced" in c for c in _halt_commands(tmp_path))
    assert apply_decision(change, status="not-reproduced", close=True, note="no-op")["ok"]


def test_close_is_behind_the_gate_password_and_on_the_cli(tmp_path: Path, repo_root: Path, monkeypatch, capsys):
    monkeypatch.setattr(gate_password, "ITERATIONS", 1_000)
    change = _analyzing(tmp_path, repo_root)
    gate_password.set_password(tmp_path, "correct horse")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    code = main(["decide", str(change), "--close", "--status", "rejected", "--note", "out of scope"])
    assert code == 1 and "interactive terminal" in capsys.readouterr().err
    assert change.is_dir() and _closed_as(tmp_path, "CHG-401") is None

    gate_password.clear_password(tmp_path, "correct horse")
    code = main(["decide", str(change), "--close", "--status", "rejected", "--note", "out of scope"])
    assert code == 0, capsys.readouterr().err
    assert _closed_as(tmp_path, "CHG-401") == "rejected"
