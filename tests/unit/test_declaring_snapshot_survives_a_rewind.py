"""Audit 2026-11, FL-9: the declaring snapshot is the product before Implement, also after a rewind.

After a gap reopen the Core walks the `declaring` gate again, and it took a second snapshot of
the tasks' product files - by then the implemented code. A task blocked and reopened after that
was "put back as the declaring gate found it": nothing was restored, and the corrected oracle
passed on the code it was meant to drive.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.installer import install
from deltafuse.core.task_snapshot import declaring_snapshot
from deltafuse.core.protocol import done
from tests.fixtures.change_builder import MockChangeBuilder, flat_records, raise_issue, record_green_attempt

BEFORE = "def limit():\n    return None\n"
AFTER = "def limit():\n    return 10\n"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _implemented_then_reopened_from_a_gap(tmp_path: Path, repo_root: Path, cid: str, tasks=None) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    code = tmp_path / "src" / "core.py"
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_bytes(BEFORE.encode())
    builder = MockChangeBuilder(tmp_path, change_id=cid, title="Snap").step_intake().step_analyze().step_specify()
    builder.step_decompose(tasks=tasks).step_declare()
    change = builder.change_dir
    assert done(change)[0]["recorded"] == ["gate declared"]  # the Core's own gate: it copies src/core.py as it is
    assert declaring_snapshot(builder.change_dir)["src/core.py"] == _sha(BEFORE)

    code.write_bytes(AFTER.encode())
    forge, builder._core_advance = builder._core_advance, lambda gate: None
    builder.step_implement()
    builder._core_advance = forge
    assert done(change)[0]["recorded"] == ["gate implemented"]

    (change / "verification.md").write_text("# V\n\n- Outcome: spec-gap\n", encoding="utf-8")
    return_change(change, to="analyze", note="a row is missing")
    builder.rework("analyze")
    assert done(change)[1] == 0  # the gap pass: `analyzed` again
    builder.specify_slices()
    assert apply_decision(change, status="accepted", spec=True)["change_status"] == "specified"
    assert done(change)[1] == 0  # Decompose's done: decomposed, and declared on the Red that stands
    walked = [r for r in flat_records(change) if r.get("kind") == "gate" and r.get("gate") == "declared"]
    assert len(walked) == 2  # the declaring gate was passed a second time
    return change


def test_the_second_declaring_gate_keeps_the_first_snapshot(tmp_path: Path, repo_root: Path):
    change = _implemented_then_reopened_from_a_gap(tmp_path, repo_root, "CHG-810")
    assert declaring_snapshot(change)["src/core.py"] == _sha(BEFORE)

    # Implement again; the oracle proves wrong, the task is blocked, the human reopens it.
    record_green_attempt(change, "TASK-001")
    # The Worker's `done --blocked` (3.4 П9).
    data, code = raise_issue(change, "oracle wrong")
    assert code == 0 and data["recorded"] == ["issue TASK-001"], data
    result = return_change(change, to="declare", task="TASK-001", note="oracle wrong")
    assert "src/core.py" in result["written"]
    assert (tmp_path / "src" / "core.py").read_bytes() == BEFORE.encode()


def test_a_file_a_task_gained_after_the_first_gate_is_snapshotted_as_it_is(tmp_path: Path, repo_root: Path):
    """The other side of "keep the first": a path the first gate never saw has no earlier copy,
    so the second gate takes it."""
    tasks = [{"id": "TASK-001", "slice": "system.core", "depends_on": [], "allowed_paths": ["src/core.py"]}]
    install(target_dir=tmp_path, framework_root=repo_root)
    code = tmp_path / "src" / "core.py"
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_bytes(BEFORE.encode())
    builder = MockChangeBuilder(tmp_path, change_id="CHG-811", title="Snap").step_intake().step_analyze().step_specify()
    builder.step_decompose(tasks=tasks).step_declare()
    assert done(builder.change_dir)[0]["recorded"] == ["gate declared"]

    from deltafuse.core import manifest
    from deltafuse.core.task_snapshot import declaring_paths, record_declaring_snapshot
    from tests.fixtures.change_builder import record

    extra = tmp_path / "src" / "extra.py"
    extra.write_bytes(b"X = 1\n")
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(task.read_text(encoding="utf-8").replace("allowed_paths: [src/core.py]", "allowed_paths: [src/core.py, src/extra.py]"), encoding="utf-8")
    code.write_bytes(AFTER.encode())
    # The declared gate recorded a second time (after a reopen voided it), as `done` records it.
    record(builder.change_dir, "CHG-811", "decide", {"subject": "task:TASK-001", "decision": "returned", "to": "declare",
                                                     "task": "TASK-001", "void_from": "declared"}, by="human")
    copies = record_declaring_snapshot(tmp_path, builder.change_dir)
    record(builder.change_dir, "CHG-811", "gate", {"gate": "declared", "copied": declaring_paths(builder.change_dir)},
           copies, manifest.record_tree(tmp_path, builder.change_dir))
    snapshot = declaring_snapshot(builder.change_dir)
    assert snapshot == {"src/core.py": _sha(BEFORE), "src/extra.py": _sha("X = 1\n")}
