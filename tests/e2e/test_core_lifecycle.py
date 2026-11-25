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
        "from pathlib import Path\n\n\ndef test_flag():\n"
        f"    assert {flag!r} in Path('src/core.py').read_text(encoding='utf-8'), "
        f"'{task_id} not implemented'\n",
        encoding="utf-8",
    )
    return test.relative_to(product).as_posix()


def _templates(product: Path) -> None:
    """`workflow.tests` with this interpreter: the Core runs the tests itself (3.4 П3)."""
    from tests.fixtures.evidence_kit import pytest_templates

    config = product / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["tests"] = pytest_templates("tests")
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _implement(product: Path, task_id: str) -> None:
    core = product / "src" / "core.py"
    core.parent.mkdir(parents=True, exist_ok=True)
    before = core.read_text(encoding="utf-8") if core.is_file() else ""
    core.write_text(before + f"FEATURE_{task_id[-3:]} = True\n", encoding="utf-8")


def test_change_reaches_converged_through_core_commands_only(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    _templates(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "core.py").write_text("X = 0\n", encoding="utf-8")  # the product the oracles read
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-990", title="Core only")
        .step_intake()
        .step_analyze()
        .step_specify()
        .step_decompose(
            tasks=[
                {"id": "TASK-001", "slice": "system.core", "depends_on": []},
                {"id": "TASK-002", "slice": "system.core", "depends_on": ["TASK-001"]},
            ]
        )
    )
    change = builder.change_dir

    # Declare: each task gets its Red oracle, then the gate closes from decomposed. The Core runs the
    # task's test file itself (3.4 П3): no command from the Worker.
    for task_id in TASKS:
        selected = _next(tmp_path)
        assert (selected.skill, selected.task) == ("declare", task_id)
        _oracle(tmp_path, task_id)
        red = run_evidence(change, phase="red", task=task_id)
        assert red.authentic, red.payload
    assert _gate_holds(tmp_path, "declared")
    assert check_gate(change, "declared") == []
    assert _done(change) == ["gate declared"]

    # Implement: Green per task (the frozen tests run on their own), then the gate closes from declared.
    for task_id in TASKS:
        selected = _next(tmp_path)
        assert (selected.skill, selected.task) == ("implement", task_id)
        _implement(tmp_path, task_id)
        outcome = run_evidence(change, phase="green", task=task_id)
        assert outcome.authentic and outcome.payload["result"] == "passed", outcome.errors

    # TASK-002 moved src/** after TASK-001's Green: no Green is taken again (owner's decision 5) - the
    # Core runs the whole suite once on this tree in the `done` that records the gate.
    assert _answer(tmp_path)["requirement"] == {"id": "implemented.suite", "owner": "core", "unit": None}
    assert _done(change) == ["run implemented.suite", "gate implemented"]

    # Verify: the Worker writes the report and maps the evidence, the Core closes.
    assert _next(tmp_path).skill == "verify"
    (change / "verification.md").write_text(
        "# Change Verification\n\n- Outcome: `converged`\n\nBoth claims verified.\n",
        encoding="utf-8",
    )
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
    `advance --gate decomposed`. 3.4 П4: Specify is a step of every Change - a slice whose requirements
    stand says `done`, writes no spec-delta.md, and with no claim that expects a new behaviour the
    `specified` gate needs no human."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-991", title="Bug").step_intake(
        intent="bugfix", claim_kind="constraint").step_analyze()
    assert _done(builder.change_dir) == ["gate analyzed"]
    assert _done(builder.change_dir) == ["done specify system.core", "gate specified"]
    assert not (builder.change_dir / "spec-delta.md").exists()
    assert gates.fold(builder.change_dir).spec_verdict() is None
    builder._core_advance = lambda gate, **kw: None  # the Worker writes tasks; `done` records
    builder.step_decompose()
    assert check_gate(builder.change_dir, "decomposed") == []
    # 3.4 П3: `done` runs the baseline suite (the decomposed gate's last requirement), then records the gate.
    assert _done(builder.change_dir) == ["run decomposed.baseline", "gate decomposed"]
    assert gates.fold(builder.change_dir).chain_errors == []
    assert _next(tmp_path).skill == "declare"


def test_ops_route_change_is_routed_by_the_queue_to_converged(tmp_path: Path, repo_root: Path):
    """An ops task's allowed_paths (docs/ops/**) escaped the default slice
    bounds (src, tests, docs/spec): the queue blocked every ops Change at
    declare, though each Core command worked when run by hand."""
    install(target_dir=tmp_path, framework_root=repo_root)
    _templates(tmp_path)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-992", title="Ops", route="ops")
        .step_through_decompose()
    )
    change = builder.change_dir
    runbook = tmp_path / "docs" / "ops" / "runbook.md"
    # Owner's decision 7: the Worker writes the check file, the Core runs it by `workflow.tests.check`.
    check = change / "checks" / "TASK-001.py"
    check.parent.mkdir(parents=True)
    check.write_text("from pathlib import Path\np = Path('docs/ops/runbook.md')\n"
                     "raise SystemExit(0 if p.is_file() and 'RUNBOOK' in p.read_text() else 1)\n", encoding="utf-8")

    selected = _next(tmp_path)
    assert (selected.skill, selected.task) == ("declare", "TASK-001")
    assert run_evidence(change, phase="red", task="TASK-001").authentic
    assert _gate_holds(tmp_path, "declared")
    assert _done(change) == ["gate declared"]

    assert (_next(tmp_path).skill, _next(tmp_path).task) == ("implement", "TASK-001")
    runbook.parent.mkdir(parents=True, exist_ok=True)
    runbook.write_text("RUNBOOK\n", encoding="utf-8")
    assert run_evidence(change, phase="green", task="TASK-001").authentic
    assert _gate_holds(tmp_path, "implemented")
    assert _done(change) == ["gate implemented"]

    assert _next(tmp_path).skill == "verify"
    (change / "verification.md").write_text(
        "# Change Verification\n\n- Outcome: `converged`\n", encoding="utf-8"
    )
    write_coverage(change)
    assert check_gate(change, "converged") == []
    assert _done(change)[0] == "gate converged"


# df-gates #1: `advance --gate decomposed` from `analyzed` is the bugfix path (spec unchanged); it
# worked for any Change, so a feature skipped the specification Human Gate and converged and
# archived with spec-delta.md still `proposed`.
_DELTA = (
    "---\nchange: {cid}\n"
    "---\n\n## system.core\n\nNew REQ-01\n"
)


def test_a_feature_cannot_skip_the_spec_human_gate_to_decompose(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-992", title="Feature").step_intake().step_analyze()
    assert _done(builder.change_dir) == ["gate analyzed"]
    (builder.change_dir / "spec-delta.md").write_text(_DELTA.format(cid="CHG-992"), encoding="utf-8")
    builder._core_advance = lambda gate, **kw: None  # the Worker writes tasks; `done` records
    builder.step_decompose()

    # `done` cannot step over the human: it records the slice's Specify and halts at the verdict (3.4 П4: the
    # difference is empty, and the request's claim expects a new behaviour).
    data, code = protocol_done(builder.change_dir)
    assert code == 0 and "gate decomposed" not in data["recorded"]
    assert data["requirement"]["id"] == "specified.verdict" and data["halt"]["kind"] == "spec"
    assert gates.fold(builder.change_dir).held.get("decomposed") is None


def test_a_bugfix_that_changes_the_spec_goes_through_specify(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    # Intent is Intake's: the gates read it from the intake receipt (audit 2026-11, FL-1).
    builder = MockChangeBuilder(tmp_path, change_id="CHG-993", title="Bug").step_intake(intent="bugfix").step_analyze()
    (builder.change_dir / "spec-delta.md").write_text(_DELTA.format(cid="CHG-993"), encoding="utf-8")
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("Core requirement.", "Core requirement, fixed."),
                    encoding="utf-8")
    builder.vouch_written()  # the spec delta as the Writer records it
    # 3.4 П10: the Change's difference to the specification is not empty: the human answers it.
    assert _done(builder.change_dir) == ["gate analyzed"]
    assert gates.fold(builder.change_dir).current == "specified"
    builder._core_advance = lambda gate, **kw: None
    builder.step_decompose()
    assert any("no human accepted it" in e for e in check_gate(builder.change_dir, "decomposed"))


def test_converged_needs_the_human_for_a_specification_change(tmp_path: Path, repo_root: Path):
    """3.4 П4: one rule after `specified` - no verdict, the difference is empty. Receipts forged past Specify
    are the documented limitation of unkeyed records (docs/contracts/leash.md); the specification the
    Change wrote is the Core's fact, and no verdict covers it."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-994", title="Feature").step_intake().step_analyze()
    builder.step_decompose().step_declare().step_implement().step_verify()  # receipts forged past Specify
    assert not any("docs/spec" in e for e in check_gate(builder.change_dir, "converged"))

    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nNew.\n", encoding="utf-8")
    errors = check_gate(builder.change_dir, "converged")
    assert any("REQ-02 (added)" in e and "no human accepted it" in e for e in errors), errors

    # Accepted by hand, with no receipt from deltafuse decide: still not the human's.
    delta = builder.change_dir / "spec-delta.md"
    delta.write_text(_DELTA.format(cid="CHG-994").replace("change: CHG-994", "change: CHG-994\nstatus: accepted"),
                     encoding="utf-8")
    assert any("no human accepted it" in e for e in check_gate(builder.change_dir, "converged"))


def test_the_golden_walk_through_specify_still_converges(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-995", title="Feature").step_intake().step_analyze()
    builder.step_specify().step_decompose().step_declare().step_implement().step_verify()
    assert check_gate(builder.change_dir, "converged") == []
