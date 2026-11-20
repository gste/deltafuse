"""DF3-002: full lifecycle to archive for code, docs and ops routes.

3.4 П9: there is no `archive` command - `done` closes a Change whose `converged` gate is recorded,
`decide --close` one the human closes; the archive reads the records, never a status."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.core.archiver import archive_change
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder


def _full_change(tmp_path: Path, repo_root: Path, change_id: str, route: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return (
        MockChangeBuilder(tmp_path, change_id=change_id, title=route.title(), route=route)
        .step_through_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )


_ROUTE_IDS = {"code": "CHG-910", "docs": "CHG-920", "ops": "CHG-930"}


@pytest.mark.parametrize("route", ["code", "docs", "ops"])
def test_route_reaches_archive_with_passing_converged_gate(
    tmp_path: Path, repo_root: Path, route: str
):
    change_id = _ROUTE_IDS[route]
    builder = _full_change(tmp_path, repo_root, change_id, route)

    assert check_gate(builder.change_dir, "converged") == []

    from deltafuse.core.gates import fold
    from deltafuse.core.protocol import done

    data, code = done(builder.change_dir)
    assert code == 0 and data["recorded"][0].startswith("archive "), data
    [dest] = (tmp_path / "docs" / "archive" / "changes").glob(f"*-{change_id}")
    assert not builder.change_dir.exists()
    assert ((fold(dest).archived or {}).get("act") or {}).get("reason") == "converged"


def test_hand_set_terminal_rejected_does_not_archive(tmp_path: Path, repo_root: Path):
    """df-gates #6: a terminal status written by hand is not evidence. Before, this test
    expected a hand-set `rejected` to archive (DF3-002); the human's recorded verdict
    (`decide --close`) is what an explicit non-converged outcome is now."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-940", title="Hand").step_intake().step_analyze()
    builder._update_change_yaml({"status": "rejected"})

    # 3.4 П9: the status is not read; neither `converged` nor the human's close is recorded.
    with pytest.raises(Exception, match="converged` gate is not recorded"):
        archive_change(builder.change_dir)
    assert builder.change_dir.is_dir()


def test_human_rejected_archives_without_converged_gate(tmp_path: Path, repo_root: Path):
    """DF3-002: explicit non-converged terminal outcomes keep their own policy —
    no converged gate replay, but still archived atomically."""
    from deltafuse.core.decide import apply_decision

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-941", title="Rejected").step_intake().step_analyze()
    apply_decision(builder.change_dir, status="rejected", close=True, note="Unfeasible")

    # 3.4 П9 (decision 1): the human's close archives the Change in one act - no converged gate,
    # the verdict and the archive record in its journal.
    assert not builder.change_dir.exists()
    [dest] = (tmp_path / "docs" / "archive" / "changes").glob("*-CHG-941")
    from deltafuse.core.gates import fold

    state = fold(dest)
    assert state.closed is not None and state.archived is not None and state.held.get("converged") is None


def test_a_hand_set_converged_does_not_archive(
    tmp_path: Path, repo_root: Path
):
    """A hand-set `converged` without its gate must not archive (there is no `--force` any more:
    the archive is the Core's own step)."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-950", title="Force")
        .step_intake()
    )
    builder._update_change_yaml({"status": "converged"})

    with pytest.raises(Exception, match="converged` gate is not recorded"):
        archive_change(builder.change_dir)
