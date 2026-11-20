"""E2E: a Change from decomposed to converged, moved only by the Core.

The golden workflow closes declaring, implemented and converged through the
change builder, which appends receipts without the Core's checks. That is how
the dead ends q0 single runs found stayed hidden: `advance` could not close a
gate from the resting status, the gates asked for one task of many, and the
queue picked steps from task statuses alone. Here every status after
decomposed is moved by `deltafuse state` or `deltafuse advance`, every
evidence file is written by the evidence runner, and the queue is asked what
comes next at each point - the path a Worker walks.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

from deltafuse.core.analyze import write_coverage
from deltafuse.core.evidence import run_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from deltafuse.core import gates
from deltafuse.core.protocol import done as protocol_done
from tests.fixtures.change_builder import MockChangeBuilder

TASKS = ("TASK-001", "TASK-002")


def _next(product: Path):
    """What `next` hands the Worker: its skill, the task it names, its instruction."""
    from types import SimpleNamespace

    data = _answer(product)
    req = data.get("requirement") or {}
    task = req.get("unit") if str(req.get("id") or "").startswith(("declared.", "implemented.")) else None
    return SimpleNamespace(skill=data["skill"], step=data["step"], task=task, reason=data["instruction"])


def _done(change: Path) -> list[str]:
    """`deltafuse done <change>`: what it recorded (3.4 П9 - `advance` is gone)."""
    return protocol_done(change)[0]["recorded"]


def _answer(product: Path) -> dict:
    """`deltafuse next --json` (schema 2) for the product."""
    from deltafuse.core.protocol import next_payload

    return next_payload(product)[0]


def _gate_holds(product: Path, gate: str) -> bool:
    """`next` names no requirement: every one of `gate` holds and `done` would record it."""
    data = _answer(product)
    return data["gate"] == gate and data["requirement"] is None and data["do"][-1].startswith("deltafuse done ")


def _oracle(product: Path, task_id: str) -> str:
    """A public oracle: the task's feature flag in src/core.py."""
    name = task_id.lower().replace("-", "_")
    test = product / "tests" / f"test_{name}.py"
    test.parent.mkdir(parents=True, exist_ok=True)
    flag = f"FEATURE_{task_id[-3:]} = True"
    test.write_text(
        "from pathlib import Path\n"
        f"assert {flag!r} in Path('src/core.py').read_text(encoding='utf-8'), "
        f"'{task_id} not implemented'\n",
        encoding="utf-8",
    )
    return test.relative_to(product).as_posix()


def _implement(product: Path, task_id: str) -> None:
    core = product / "src" / "core.py"
    core.parent.mkdir(parents=True, exist_ok=True)
    before = core.read_text(encoding="utf-8") if core.is_file() else ""
    core.write_text(before + f"FEATURE_{task_id[-3:]} = True\n", encoding="utf-8")


def test_change_reaches_converged_through_core_commands_only(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-990", title="Core only")
        .step_intake()
        .step_analyze()
        .step_specify()
        .step_decompose(
            tasks=[
                {"id": "TASK-001", "slice": "SLICE-01", "depends_on": []},
                {"id": "TASK-002", "slice": "SLICE-01", "depends_on": ["TASK-001"]},
            ]
        )
    )
    change = builder.change_dir
    oracles = {task_id: _oracle(tmp_path, task_id) for task_id in TASKS}

    # Declare: each task gets its Red oracle, then the gate closes from decomposed.
    for task_id in TASKS:
        selected = _next(tmp_path)
        assert (selected.skill, selected.task) == ("declare", task_id)
        red = run_evidence(
            change,
            phase="red",
            task=task_id,
            argv=[sys.executable, oracles[task_id]],
            changed_paths=[oracles[task_id]],
        )
        assert red.authentic, red.payload
    assert _gate_holds(tmp_path, "declared")
    assert check_gate(change, "declared") == []
    assert _done(change) == ["gate declared"]

    # Implement: Green and Regression per task, then the gate closes from declared.
    for task_id in TASKS:
        selected = _next(tmp_path)
        assert (selected.skill, selected.task) == ("implement", task_id)
        _implement(tmp_path, task_id)
        for phase in ("green", "regression"):
            outcome = run_evidence(
                change,
                phase=phase,
                task=task_id,
                argv=[sys.executable, oracles[task_id]],
                changed_paths=["src/core.py"],
            )
            assert outcome.payload["result"] == "passed", outcome.payload

    # TASK-002 moved src/**, so TASK-001's evidence no longer proves its oracle on
    # the code the gate closes over: the queue sends the Worker to re-run it.
    selected = _next(tmp_path)
    assert (selected.skill, selected.task) == ("implement", "TASK-001")
    assert _answer(tmp_path)["requirement"]["id"] == "implemented.current"
    assert "record it again on the current tree" in selected.reason
    assert any("record it again on the current tree" in e for e in check_gate(change, "implemented"))
    for phase in ("green", "regression"):
        run_evidence(
            change,
            phase=phase,
            task="TASK-001",
            argv=[sys.executable, oracles["TASK-001"]],
            changed_paths=["src/core.py"],
        )
    assert _gate_holds(tmp_path, "implemented")
    assert check_gate(change, "implemented") == []
    assert _done(change) == ["gate implemented"]

    # Verify: the Worker writes the report and maps the evidence, the Core closes.
    assert _next(tmp_path).skill == "verify"
    (change / "verification.md").write_text(
        "# Change Verification\n\n- Outcome: `converged`\n\nBoth claims verified.\n",
        encoding="utf-8",
    )
    run_evidence(change, phase="verification", task=None, argv=[sys.executable, oracles["TASK-002"]])
    # The Core maps claims to their tasks and evidence; the Worker does not
    # write that structure by hand.
    write_coverage(change)
    claim = yaml.safe_load((change / "coverage.yaml").read_text(encoding="utf-8"))["claims"]["CR-001"]
    assert claim["tasks"] == ["TASK-001", "TASK-002"]
    assert claim["evidence"]["green"] == "evidence/green/TASK-001.yaml"
    assert check_gate(change, "converged") == []
    recorded = _done(change)
    # 3.4 П9 (decision 1): recording `converged` closes the Change to the archive.
    assert recorded[0] == "gate converged" and recorded[1].startswith("archive ")
    [archived] = (tmp_path / "docs" / "archive" / "changes").glob("*-CHG-990")
    assert gates.fold(archived).chain_errors == [] and gates.fold(archived).archived is not None
    remaining = _answer(tmp_path)
    assert remaining["change"] is None and remaining["halt"]["kind"] == "done"


def test_bugfix_goes_from_analyzed_to_decomposed_through_the_core(tmp_path: Path, repo_root: Path):
    """The queue sends a bugfix from analyzed to decompose, but the transition
    table had no analyzed -> decomposed, and the specified gate needs a
    spec-delta a bugfix does not write: every bugfix Change stopped at
    `advance --gate decomposed`."""
    install(target_dir=tmp_path, framework_root=repo_root)
    # Intent is Intake's: the gates read it from the intake receipt (audit 2026-11, FL-1).
    builder = MockChangeBuilder(tmp_path, change_id="CHG-991", title="Bug").step_intake(intent="bugfix").step_analyze()
    # Specify is not needed (a bugfix on an unchanged specification): `done` records it `skipped`
    # right after `analyzed`, on the way to Decompose.
    assert _done(builder.change_dir) == ["gate analyzed", "gate specified"]
    assert gates.fold(builder.change_dir).held["specified"]["act"]["skipped"] is True
    builder._core_advance = lambda gate, **kw: None  # the Worker writes tasks; `done` records
    builder.step_decompose()
    assert check_gate(builder.change_dir, "decomposed") == []
    assert _done(builder.change_dir) == ["gate decomposed"]
    assert gates.fold(builder.change_dir).chain_errors == []
    assert _next(tmp_path).skill == "declare"


def test_ops_route_change_is_routed_by_the_queue_to_converged(tmp_path: Path, repo_root: Path):
    """An ops task's allowed_paths (docs/ops/**) escaped the default slice
    bounds (src, tests, docs/spec): the queue blocked every ops Change at
    declare, though each Core command worked when run by hand."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-992", title="Ops", route="ops")
        .step_through_decompose()
    )
    change = builder.change_dir
    runbook = tmp_path / "docs" / "ops" / "runbook.md"
    oracle = [
        sys.executable,
        "-c",
        "from pathlib import Path; p = Path('docs/ops/runbook.md'); "
        "raise SystemExit(0 if p.is_file() and 'RUNBOOK' in p.read_text() else 1)",
    ]

    selected = _next(tmp_path)
    assert (selected.skill, selected.task) == ("declare", "TASK-001")
    run_evidence(change, phase="red", task="TASK-001", argv=oracle, changed_paths=["docs/ops/runbook.md"])
    assert _gate_holds(tmp_path, "declared")
    assert _done(change) == ["gate declared"]

    assert (_next(tmp_path).skill, _next(tmp_path).task) == ("implement", "TASK-001")
    runbook.parent.mkdir(parents=True, exist_ok=True)
    runbook.write_text("RUNBOOK\n", encoding="utf-8")
    run_evidence(change, phase="green", task="TASK-001", argv=oracle, changed_paths=["docs/ops/runbook.md"])
    assert _gate_holds(tmp_path, "implemented")
    assert _done(change) == ["gate implemented"]

    assert _next(tmp_path).skill == "verify"
    (change / "verification.md").write_text(
        "# Change Verification\n\n- Outcome: `converged`\n", encoding="utf-8"
    )
    run_evidence(change, phase="verification", task=None, argv=oracle)
    write_coverage(change)
    assert check_gate(change, "converged") == []
    assert _done(change)[0] == "gate converged"


# df-gates #1: `advance --gate decomposed` from `analyzed` is the bugfix path (spec unchanged); it
# worked for any Change, so a feature skipped the specification Human Gate and converged and
# archived with spec-delta.md still `proposed`.
_DELTA = (
    "---\nchange: {cid}\nstatus: proposed\nslices: [SLICE-01]\n"
    "added: [docs/spec/core.md#REQ-01]\nmodified: []\nremoved: []\n---\n\n# Spec Delta\nNew REQ-01\n"
)


def test_a_feature_cannot_skip_the_spec_human_gate_to_decompose(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-992", title="Feature").step_intake().step_analyze()
    assert _done(builder.change_dir) == ["gate analyzed"]
    (builder.change_dir / "spec-delta.md").write_text(_DELTA.format(cid="CHG-992"), encoding="utf-8")
    builder._core_advance = lambda gate, **kw: None  # the Worker writes tasks; `done` records
    builder.step_decompose()

    # 3.4 П9: `decomposed.spec` - only the specification the human accepted lets Decompose close.
    errors = check_gate(builder.change_dir, "decomposed")
    assert any("not accepted by the human" in e for e in errors), errors
    # `done` cannot step over the human: it records the slice's Specify and halts at the verdict.
    data, code = protocol_done(builder.change_dir)
    assert code == 0 and "gate decomposed" not in data["recorded"]
    assert data["requirement"]["id"] == "specified.verdict" and data["halt"]["kind"] == "spec"
    assert gates.fold(builder.change_dir).held.get("decomposed") is None


def test_a_bugfix_that_changes_the_spec_goes_through_specify(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    # Intent is Intake's: the gates read it from the intake receipt (audit 2026-11, FL-1).
    builder = MockChangeBuilder(tmp_path, change_id="CHG-993", title="Bug").step_intake(intent="bugfix").step_analyze()
    (builder.change_dir / "spec-delta.md").write_text(_DELTA.format(cid="CHG-993"), encoding="utf-8")
    # The delta changes the specification: Specify is not skipped (`specified.needed`).
    assert _done(builder.change_dir) == ["gate analyzed"]
    assert gates.fold(builder.change_dir).current == "specified"
    builder._core_advance = lambda gate, **kw: None
    builder.step_decompose()
    assert any("spec-delta.md" in e for e in check_gate(builder.change_dir, "decomposed"))


def test_converged_and_archive_need_the_accepted_spec_delta(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-994", title="Feature").step_intake().step_analyze()
    builder.step_decompose().step_declare().step_implement().step_verify()  # receipts forged past Specify
    assert any("spec-delta.md" in e for e in check_gate(builder.change_dir, "converged"))

    delta = builder.change_dir / "spec-delta.md"
    delta.write_text(_DELTA.format(cid="CHG-994").replace("added: [docs/spec/core.md#REQ-01]", "added: []"), encoding="utf-8")
    errors = check_gate(builder.change_dir, "converged")
    assert any("spec-delta.md" in e and "accepted" in e for e in errors), errors
    # 3.4 П9: a recorded gate is not checked again on the way to the archive - the converged gate
    # is where the accepted specification is asked; receipts forged past Specify are the
    # documented limitation of unkeyed records (docs/contracts/leash.md), not the archive's to catch.

    # Accepted by hand, with no receipt from deltafuse decide: still not the human's.
    delta.write_text(delta.read_text(encoding="utf-8").replace("status: proposed", "status: accepted"), encoding="utf-8")
    assert any("spec-delta.md" in e for e in check_gate(builder.change_dir, "converged"))


def test_the_golden_walk_through_specify_still_converges(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-995", title="Feature").step_intake().step_analyze()
    builder.step_specify().step_decompose().step_declare().step_implement().step_verify()
    assert check_gate(builder.change_dir, "converged") == []
