"""Audit 2026-11, FL-12 and FL-17: a Change status nobody recorded is not a state of the Change.

FL-12: with change.yaml set by hand to `converged` or `archived`, `deltafuse next` reported the
product done and nothing blocked; `blocked-on-decision` set by hand was ignored and work went on.
FL-17: with the status rewound by hand, `advance` "resumed" a transition under another gate's name.

3.4 П9: no status is stored or read. The Change is where its records leave it, a hand-written
`status:` decides nothing, and a gate is one record - nothing to resume half-written (section 3.6).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core import gates
from deltafuse.core.installer import install
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder


def _declared(tmp_path: Path, repo_root: Path, cid: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Hand").step_through_decompose().step_declare()
    builder._core_advance("declared")
    return builder


@pytest.mark.parametrize("status", ["converged", "archived", "blocked-on-decision"])
def test_a_hand_set_status_is_ignored(tmp_path: Path, repo_root: Path, status: str):
    builder = _declared(tmp_path, repo_root, "CHG-760")
    data = yaml.safe_load((builder.change_dir / "change.yaml").read_text(encoding="utf-8"))
    data["status"] = status
    (builder.change_dir / "change.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")

    state = gates.fold(builder.change_dir)
    assert state.last_gate == "declared" and state.archived is None and state.closed is None
    # 3.4 П9: change.yaml holds no status. One written by hand neither ends the Change nor moves it - it
    # stays where its last gate left it (Implement). 3.4 П10: the edit is a hand edit of a file whose step
    # is closed, named as such; the human restores the file or allows the edit.
    for target in (tmp_path, builder.change_dir):
        answer = next_payload(target)[0]
        assert answer["gate"] == "implemented" and answer["requirement"]["id"] == "open.package"
        assert answer["halt"]["kind"] == "blocked" and "change.yaml was written by hand" in answer["instruction"]
    assert main(["next", str(tmp_path)]) == 1
    # `done` builds on the records, not the status: nothing is archived, implemented is not recorded.
    data, code = done(builder.change_dir)
    assert data["recorded"] == [] and builder.change_dir.is_dir()
    assert gates.fold(builder.change_dir).last_gate == "declared"


def test_a_change_the_core_converged_is_named_for_its_close(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-761", title="Done").step_through_decompose()
    builder.step_declare().step_implement().step_verify()
    # Converged and not in the archive (here: the fixture recorded the gate, no `done` closed it):
    # `next` names the close as the step left (O7), and `done` makes it.
    answer = next_payload(tmp_path)[0]
    assert answer["change"] == "CHG-761" and answer["halt"] is None and "archive" in answer["instruction"]
    assert gates.fold(builder.change_dir).chain_errors == []
    data, code = done(builder.change_dir)
    assert code == 0 and data["recorded"][0].startswith("archive ")
    assert not builder.change_dir.exists()
