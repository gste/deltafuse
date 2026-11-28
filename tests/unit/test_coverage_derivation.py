"""coverage.yaml is derived from the tasks and their evidence, every time.

Audit 2026-11-16 (df-evidence #12, df-gates #3): `tasks` and `evidence` stuck after the first write -
a task added later never appeared, a cancelled task's evidence kept covering the claim - and "an
explicit link wins" let a hand edit link a claim with no task to another task's evidence. 3.4 П10: a
claim has no status (its state is folded from the records), so only the derivation is checked here.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from deltafuse.core.analyze import build_coverage_document, write_coverage
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder


def _two_slices(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    """CR-001 in system.core with TASK-001; CR-002 in system.extra, which has no task."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title="Coverage").step_intake(
        claims=["CR-001", "CR-002"]
    ).step_analyze(slices=["system.core", "system.extra"])
    builder.step_specify().step_decompose([{"id": "TASK-001", "slice": "system.core", "depends_on": []}])
    return builder


def _evidence(builder: MockChangeBuilder, task: str) -> None:
    for phase in ("red", "green"):
        folder = builder.change_dir / "evidence" / phase
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{task}.yaml").write_text("phase: x\n", encoding="utf-8")


def test_a_hand_link_does_not_cover_a_claim_without_a_task(tmp_path: Path, repo_root: Path):
    builder = _two_slices(tmp_path, repo_root, "CHG-260")
    _evidence(builder, "TASK-001")
    write_coverage(builder.change_dir)
    cov_file = builder.change_dir / "coverage.yaml"
    cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
    cov["claims"]["CR-002"]["evidence"] = {"green": "evidence/green/TASK-001.yaml"}
    cov["claims"]["CR-002"]["tasks"] = ["TASK-001"]
    cov_file.write_text(yaml.safe_dump(cov, sort_keys=False), encoding="utf-8")

    derived = build_coverage_document(builder.change_dir)
    assert derived["claims"]["CR-002"]["slice"] == "system.extra"
    assert derived["claims"]["CR-002"]["tasks"] == []
    assert derived["claims"]["CR-002"]["evidence"] == {}


def test_tasks_and_evidence_follow_the_tasks_now(tmp_path: Path, repo_root: Path):
    builder = _two_slices(tmp_path, repo_root, "CHG-261")
    _evidence(builder, "TASK-001")
    write_coverage(builder.change_dir)
    # 3.4 П9: cancelled is the human's verdict in the Change's journal, not a status.
    from tests.fixtures.change_builder import record

    record(builder.change_dir, builder.change_id, "decide",
           {"subject": "task:TASK-001", "decision": "cancelled", "note": "n"}, by="human")
    t1 = (builder.change_dir / "tasks" / "TASK-001.md").read_text(encoding="utf-8")
    (builder.change_dir / "tasks" / "TASK-002.md").write_text(t1.replace("TASK-001", "TASK-002"), encoding="utf-8")
    claim = build_coverage_document(builder.change_dir)["claims"]["CR-001"]
    assert claim["tasks"] == ["TASK-002"]
    assert "green" not in claim["evidence"]
