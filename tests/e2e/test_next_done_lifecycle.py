"""E2E: a Change driven by `next` and `done` alone, with the human's `decide` where `next` halts.

3.4 П9: the Worker's lifecycle commands are `next` and `done`; everything else it runs writes
content (`artifact write`, `evidence`). Each `done` exits 0 unless a refusal is planned, the gates
land in the journal in order, and the converged Change goes to the archive.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from deltafuse.cli import main
from deltafuse.core.evidence import run_evidence
from deltafuse.core.installer import install
from deltafuse.core.receipts import records
from tests.fixtures.change_builder import MockChangeBuilder, record_green_attempt

TASKS = ("TASK-001", "TASK-002")


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = main([*argv, "--json"])
    out, _ = capsys.readouterr()
    return code, json.loads(out)


def _oracle(product: Path, task_id: str) -> str:
    name = task_id.lower().replace("-", "_")
    test = product / "tests" / f"test_{name}.py"
    test.parent.mkdir(parents=True, exist_ok=True)
    flag = f"FEATURE_{task_id[-3:]} = True"
    test.write_text(
        "from pathlib import Path\n"
        f"assert {flag!r} in Path('src/core.py').read_text(encoding='utf-8'), '{task_id} not implemented'\n",
        encoding="utf-8",
    )
    return test.relative_to(product).as_posix()


def _implement(product: Path, task_id: str) -> None:
    core = product / "src" / "core.py"
    core.parent.mkdir(parents=True, exist_ok=True)
    before = core.read_text(encoding="utf-8") if core.is_file() else ""
    core.write_text(before + f"FEATURE_{task_id[-3:]} = True\n", encoding="utf-8")


def _tasks(builder: MockChangeBuilder, depends: dict[str, list[str]]) -> None:
    """Decompose's output, written as the Writer leaves it - no gate recorded by the fixture."""
    tasks = builder.change_dir / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    for tid, deps in depends.items():
        (tasks / f"{tid}.md").write_text(
            f"---\nid: {tid}\nchange: {builder.change_id}\nslice: SLICE-01\nkind: feature\nstatus: pending\n"
            f"depends_on: [{', '.join(deps)}]\nrequirement_delta: added\nspec_refs: [docs/spec/core.md#REQ-01]\n"
            "design_ref: null\nallowed_paths: [src/core.py]\nforbidden_paths: [src/secret.py]\n"
            "context_budget: {max_tokens: 16000, max_files: 24}\n---\n\n"
            f"# {tid}\nImplementation details\n",
            encoding="utf-8",
        )


def _spec_delta(builder: MockChangeBuilder) -> None:
    (builder.change_dir / "spec-delta.md").write_text(
        f"---\nchange: {builder.change_id}\nstatus: proposed\nslices: [SLICE-01]\nadded: []\nmodified: []\n"
        "removed: []\n---\n\n# Spec Delta\nDetails\n",
        encoding="utf-8",
    )


def _up_to_specify(tmp_path: Path, repo_root: Path, capsys, change_id: str = "CHG-950") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title="next and done").step_intake()
    change = builder.change_dir.as_posix()

    code, data = _cli(capsys, "next", str(tmp_path))
    assert (code, data["requirement"]["id"]) == (0, "intake.done")  # E5: Intake is named
    code, data = _cli(capsys, "done", change)
    assert code == 0 and data["recorded"] == ["done intake", "gate intake"]
    assert data["requirement"]["id"] == "analyzed.routing"

    builder.step_analyze()  # routing, slices; the fixture records nothing after Intake
    code, data = _cli(capsys, "done", change)
    assert code == 0 and data["recorded"] == ["gate analyzed"]
    assert (data["requirement"]["id"], data["requirement"]["unit"]) == ("specified.slice", "SLICE-01")
    return builder


def test_a_feature_goes_from_intake_to_the_archive_by_next_and_done(tmp_path: Path, repo_root: Path, capsys):
    builder = _up_to_specify(tmp_path, repo_root, capsys)
    change = builder.change_dir
    calls = 2  # done for Intake and Analyze

    _spec_delta(builder)
    code, data = _cli(capsys, "done", change.as_posix())
    calls += 1
    assert code == 0 and data["recorded"] == ["done specify SLICE-01"]
    assert data["requirement"]["id"] == "specified.verdict" and data["halt"]["kind"] == "spec"
    accept = next(c["command"] for c in data["halt"]["choices"] if c["id"].startswith("accept"))
    assert accept.endswith("--spec --status accepted")

    from deltafuse.core.transitions import set_artifact_status  # the П1 decide waits for a proposal

    set_artifact_status(change, status="specification-proposed", change_status=True)
    assert main(["decide", change.as_posix(), "--spec", "--status", "accepted"]) == 0
    capsys.readouterr()

    _tasks(builder, {"TASK-001": [], "TASK-002": ["TASK-001"]})
    oracles = {tid: _oracle(tmp_path, tid) for tid in TASKS}
    code, data = _cli(capsys, "done", change.as_posix())
    calls += 1
    assert code == 0 and data["recorded"] == ["done decompose", "gate decomposed"]

    for tid in TASKS:
        code, data = _cli(capsys, "next", str(tmp_path))
        assert (data["requirement"]["id"], data["requirement"]["unit"]) == ("declared.red", tid)
        assert run_evidence(change, phase="red", task=tid, argv=[sys.executable, oracles[tid]],
                            changed_paths=[oracles[tid]]).authentic
        code, data = _cli(capsys, "done", change.as_posix())
        calls += 1
        assert code == 0
    assert data["recorded"] == ["gate declared"]

    for tid in TASKS:
        code, data = _cli(capsys, "next", str(tmp_path))
        assert (data["requirement"]["id"], data["requirement"]["unit"]) == ("implemented.green", tid)
        _implement(tmp_path, tid)
        for phase in ("green", "regression"):
            assert run_evidence(change, phase=phase, task=tid, argv=[sys.executable, oracles[tid]],
                                changed_paths=["src/core.py"]).payload["result"] == "passed"
        code, data = _cli(capsys, "done", change.as_posix())
        calls += 1
        assert code == 0
    # TASK-002 moved src/**: TASK-001's evidence is recorded again on the current tree.
    assert (data["requirement"]["id"], data["requirement"]["unit"]) == ("implemented.current", "TASK-001")
    for phase in ("green", "regression"):
        run_evidence(change, phase=phase, task="TASK-001", argv=[sys.executable, oracles["TASK-001"]],
                     changed_paths=["src/core.py"])
    code, data = _cli(capsys, "done", change.as_posix())
    calls += 1
    assert code == 0 and data["recorded"] == ["gate implemented"]

    (change / "verification.md").write_text("# Change Verification\n\n- Outcome: `converged`\n", encoding="utf-8")
    run_evidence(change, phase="verification", task=None, argv=[sys.executable, oracles["TASK-002"]])
    code, data = _cli(capsys, "done", change.as_posix())
    calls += 1
    assert code == 0 and data["recorded"][0] == "gate converged" and data["recorded"][1].startswith("archive ")
    assert not change.exists()
    archived = next((tmp_path / "docs" / "archive" / "changes").glob("*-CHG-950"))
    gates_in_order = [r["act"]["gate"] for r in records(archived) if r["kind"] == "transition"]
    assert gates_in_order == ["intake", "analyzed", "specified", "decomposed", "declaring", "implemented", "converged"]
    # One form, ten times (section 7): not 16 commands in 14 forms.
    assert calls == 10

    code, data = _cli(capsys, "next", str(tmp_path))
    assert code == 0 and data["change"] is None and data["halt"]["kind"] == "done"
    assert main(["done", archived.as_posix()]) == 2  # closed: nothing to move


def test_done_exits_1_on_errors_and_on_a_human_halt_and_records_nothing(tmp_path: Path, repo_root: Path, capsys):
    builder = _up_to_specify(tmp_path, repo_root, capsys, "CHG-951")
    change = builder.change_dir.as_posix()
    before = len(records(builder.change_dir))
    _spec_delta(builder)
    _cli(capsys, "done", change)  # the slice's bit
    code, data = _cli(capsys, "done", change)
    assert code == 1 and data["recorded"] == [] and data["requirement"]["owner"] == "human"
    (builder.change_dir / "spec-delta.md").write_text("not frontmatter\n", encoding="utf-8")
    code, data = _cli(capsys, "done", change)
    assert code == 1 and data["recorded"] == [] and data["errors"]
    assert len(records(builder.change_dir)) == before + 1


def test_done_blocked_needs_a_green_attempt_and_halts_for_the_human(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-952").step_through_decompose().step_declare()
    builder._core_advance("declaring")
    change = builder.change_dir.as_posix()
    code, data = _cli(capsys, "done", change, "--blocked", "the oracle cannot pass")
    assert code == 1 and "Green attempt" in " ".join(data["errors"])
    record_green_attempt(builder.change_dir, "TASK-001")
    code, data = _cli(capsys, "done", change, "--blocked", "the oracle cannot pass")
    assert code == 0 and data["recorded"] == ["blocked TASK-001"]
    assert data["requirement"]["id"] == "open.blocked" and data["halt"]["kind"] == "blocked"
    assert any("--task TASK-001 --status reopened" in (c["command"] or "") for c in data["halt"]["choices"])


@pytest.mark.parametrize("where", ["no-change", "pin"])
def test_done_exits_2_when_it_cannot_move_the_change(tmp_path: Path, repo_root: Path, capsys, where: str):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-953").step_intake()
    if where == "no-change":
        assert main(["done", str(tmp_path / "docs" / "changes" / "CHG-999")]) == 2
    else:
        (tmp_path / ".deltafuse" / "transitions.jsonl").write_text("", encoding="utf-8")
        assert main(["done", builder.change_dir.as_posix()]) == 2


def test_the_bench_reads_a_done_refusal_by_its_owner():
    """A refusal that stopped at the human's requirement is a wait, not the model's retry."""
    from deltafuse.bench.journal import collect_attempts, waits_for_human

    human = {"cmd": "done", "ok": False, "owner": "human", "gate": "specified", "errors": []}
    worker = {"cmd": "done", "ok": False, "owner": "worker", "gate": "declared", "errors": ["red"]}
    assert waits_for_human(human) and not waits_for_human(worker)
    collected = collect_attempts([human, worker, {"cmd": "done", "ok": True, "gate": "declared"}])
    assert collected["human_waits"] == 1 and collected["retries"]["check_gate"] == 1
