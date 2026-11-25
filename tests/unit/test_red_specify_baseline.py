"""Red is judged against a base that holds what Specify wrote.

Fuse-Back, shopkit (2026-10-08): Specify changed `docs/spec/shared/general_utilities.md` and nobody
committed between steps (the bench runner does; a real product's host need not). Red's
Core-computed `changed_paths` took the spec file along with the test, `deltafuse evidence` said
"authentic", and the `declaring` gate refused it as outside the Declare contract - a step later,
with no way back but the human. The `specified` gate now records the digests of the uncommitted
specification files it accepted; evidence leaves out a file whose bytes still match. A spec file
changed after acceptance still counts, and evidence names it at once.
"""

from __future__ import annotations

from pathlib import Path

from deltafuse.core.evidence import run_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from tests.fixtures.change_builder import flat_records
from tests.fixtures.change_builder import MockChangeBuilder
from tests.fixtures.git import git

SPEC = "docs/spec/shared/utilities.md"


def _specified_with_uncommitted_spec(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / SPEC).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / SPEC).write_text("# utilities\n\n## REQ-U-01\n\nOld.\n", encoding="utf-8")
    git(tmp_path, "init")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-m", "base")
    builder = MockChangeBuilder(tmp_path, change_id="CHG-210", title="Blank").step_intake().step_analyze()
    # The slice cites the file Specify changes, so the human's acceptance covers the change (3.4 П4: with no
    # verdict the difference must be empty).
    slice_file = builder.change_dir / "slices" / "system.core.md"
    slice_file.write_text(slice_file.read_text(encoding="utf-8").replace(
        "- docs/spec/core.md#REQ-01", f"- docs/spec/core.md#REQ-01\n- {SPEC}#REQ-U-01"), encoding="utf-8")
    builder.vouch_written()
    (tmp_path / SPEC).write_text("# utilities\n\n## REQ-U-01\n\nNew: is_blank.\n", encoding="utf-8")
    return builder.step_specify()


def _red(tmp_path: Path, builder: MockChangeBuilder):
    test = tmp_path / "tests" / "test_task-001.py"
    test.parent.mkdir(parents=True, exist_ok=True)
    test.write_text("def test_blank():\n    assert 1 == 2\n", encoding="utf-8")
    return run_evidence(
        builder.change_dir, phase="red", task="TASK-001",
    )


def test_the_specified_gate_records_the_uncommitted_spec(tmp_path: Path, repo_root: Path):
    _specified_with_uncommitted_spec(tmp_path, repo_root)
    from deltafuse.core.manifest import load

    builder_dir = tmp_path / "docs" / "changes" / "CHG-210"
    specified = [r for r in flat_records(builder_dir) if r.get("gate") == "specified"]
    assert specified and SPEC in (load(builder_dir, specified[-1]["tree"]["spec"]) or {})


def test_red_leaves_out_the_spec_specify_wrote(tmp_path: Path, repo_root: Path):
    builder = _specified_with_uncommitted_spec(tmp_path, repo_root).step_decompose()
    outcome = _red(tmp_path, builder)
    assert SPEC not in outcome.payload["changed_paths"]
    assert "tests/test_task-001.py" in outcome.payload["changed_paths"]
    assert not any("outside the phase contract" in e for e in outcome.errors), outcome.errors
    gate = check_gate(builder.change_dir, "declared")
    assert not any(SPEC in e for e in gate), gate
