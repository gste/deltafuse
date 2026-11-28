"""`deltafuse next` on the gate table (3.4 П9): one answer, a Worker's requirement before a human's."""

import json
from pathlib import Path

import pytest
import yaml

from deltafuse.cli import main
from deltafuse.core import gates
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.installer import install
from deltafuse.core.protocol import exit_code, next_payload
from deltafuse.core.context import PHASE_CONTRACTS
from deltafuse.core.steps import STEP_CONTRACTS
from tests.fixtures.change_builder import MockChangeBuilder


def _write_proposed_dec(tmp_path: Path, change_id: str, dec_id: str = "DEC-0001", title: str = "Pick a store") -> Path:
    dec_dir = tmp_path / "docs" / "decisions"
    dec_dir.mkdir(parents=True, exist_ok=True)
    path = dec_dir / f"{dec_id}-test.md"
    path.write_text(
        "---\n"
        f"id: {dec_id}\n"
        f"title: {title}\n"
        "kind: architecture\n"
        "status: proposed\n"
        "owner: ghost\n"
        f"change: {change_id}\n"
        "affects: {capabilities: [], spec_refs: []}\n"
        "---\n# Decision\n",
        encoding="utf-8",
    )
    return path


def _next(path: Path) -> tuple[dict, int]:
    """`deltafuse next --json` for a product root or a Change directory, and its exit code."""
    data, _ = next_payload(path)
    return data, exit_code(data)


def _req(data: dict) -> str | None:
    return (data.get("requirement") or {}).get("id")


def test_step_contracts_match_phase_contracts():
    assert set(STEP_CONTRACTS) == set(PHASE_CONTRACTS)
    assert all(spec.get("phase") == name for name, spec in STEP_CONTRACTS.items())
    assert STEP_CONTRACTS["declare"]["gate"] == "declared"
    assert STEP_CONTRACTS["implement"]["gate"] == "implemented"


def test_next_picks_lowest_change_id(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-031", title="Later").step_intake().step_analyze()
    MockChangeBuilder(tmp_path, change_id="CHG-030", title="Earlier").step_intake()
    data, code = _next(tmp_path)
    assert code == 0
    # E5 (3.4 П9): a Change whose request is written is at Intake until the Worker says `done`.
    assert data["change"] == "CHG-030"
    assert data["skill"] == "intake" and data["gate"] == "intake"
    assert _req(data) == "intake.done"
    assert [row["change"] for row in data["waiting"]] == ["CHG-031"]


def test_next_declare_binds_first_pending_task(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-032", title="Tasks").step_through_decompose()
    data, code = _next(tmp_path)
    assert code == 0
    assert data["skill"] == "declare"
    assert data["requirement"] == {"id": "declared.red", "owner": "worker", "unit": "TASK-001"}
    assert data["path"] == builder.change_dir.relative_to(tmp_path).as_posix()
    assert any("--phase red --task TASK-001" in cmd for cmd in data["do"])
    assert data["do"][-1] == f"deltafuse done {data['path']}"


def test_next_empty_product_is_done(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    data, code = _next(tmp_path)
    assert code == 0
    assert data["change"] is None
    assert data["intake_pending"] is False
    assert data["halt"]["kind"] == "done"


def test_next_json_empty_product_has_done_halt(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)

    ret = main(["next", str(tmp_path), "--json"])
    out, _ = capsys.readouterr()
    assert ret == 0
    data = json.loads(out)
    # ref-m03-347 (2026-10-07): a ready intake step next to a "done" halt was read as work,
    # and the Worker opened a second Change from a request already delivered.
    assert data["schema_version"] == 2
    assert data["change"] is None and data["requirement"] is None and data["do"] == []
    assert data["halt"]["kind"] == "done"
    assert "Do not start a Change unless the human" in data["halt"]["prompt"]
    assert data["write"] == []


def test_next_blocked_on_decision_exits_without_ready(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-033", title="Blocked").step_intake()
    _write_proposed_dec(tmp_path, "CHG-033")
    data, code = _next(tmp_path)
    assert code == 1
    assert data["change"] == "CHG-033"
    assert data["requirement"]["owner"] == "human" and _req(data) == "open.decisions"
    assert data["do"] == []
    assert main(["next", str(tmp_path)]) == 1


def test_next_json_and_no_writes(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-034", title="Json").step_intake()
    builder._core_advance("intake")

    before = (builder.change_dir / "change.yaml").read_text(encoding="utf-8")
    ret = main(["next", str(tmp_path), "--json"])
    out, _ = capsys.readouterr()
    assert ret == 0
    data = json.loads(out)
    assert data["skill"] == "analyze"
    assert data["change"] == "CHG-034"
    assert data["halt"] is None
    assert data["write"] and data["read"]  # the analyze step's envelope
    assert (builder.change_dir / "change.yaml").read_text(encoding="utf-8") == before


def test_next_change_scope_and_waiting(tmp_path: Path, repo_root: Path, capsys):
    """`--step` is gone (3.4 П9): a Change directory scopes `next` to that Change; the others wait."""
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-035", title="A").step_intake()
    later = MockChangeBuilder(tmp_path, change_id="CHG-036", title="B").step_through_decompose()
    ret = main(["next", str(tmp_path)])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert "CHG-035" in out and "waiting: CHG-036 declared.red (worker)" in out
    ret = main(["next", str(later.change_dir)])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert "CHG-036" in out
    assert "TASK-001" in out
    assert "/declare" in out
    assert "CHG-035" not in out


def test_next_implement_after_target_confirmed(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-037", title="Impl")
        .step_through_decompose()
        .step_declare()
    )
    # Implement opens only after the Core recorded the declare gate.
    builder._core_advance("declared")
    data, _ = _next(tmp_path)
    assert data["skill"] == "implement"
    assert data["requirement"] == {"id": "implemented.green", "owner": "worker", "unit": "TASK-001"}


def test_next_human_declare_text(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-038", title="Human declare").step_through_decompose()
    rel = builder.change_dir.relative_to(tmp_path).as_posix()
    before = (builder.change_dir / "change.yaml").read_text(encoding="utf-8")
    ret = main(["next", str(builder.change_dir), "--human"])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert f"write: {rel}/evidence/red/**" in out
    assert f"do: deltafuse done {rel}" in out
    assert "advance" not in out and "check-gate" not in out  # the Worker closes nothing by name
    assert "deltafuse evidence" in out and "--phase red" in out
    assert (builder.change_dir / "change.yaml").read_text(encoding="utf-8") == before


def test_next_human_blocked_is_human_gate(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-039", title="Human blocked").step_intake()
    _write_proposed_dec(tmp_path, "CHG-039")
    ret = main(["next", str(tmp_path), "--human"])
    out, _ = capsys.readouterr()
    assert ret == 1
    assert "halt: decision" in out
    assert "Do not pick" in out
    assert "CHG-039" in out
    assert "\ndo:" not in out


def test_next_analyze_json_names_routing_pass(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-055", title="Pass json").step_intake()
    builder._core_advance("intake")

    before = (builder.change_dir / "change.yaml").read_text(encoding="utf-8")
    ret = main(["next", str(tmp_path), "--json"])
    out, _ = capsys.readouterr()
    assert ret == 0
    data = json.loads(out)
    assert data["skill"] == "analyze"
    assert data["requirement"] == {"id": "analyzed.routing", "owner": "worker", "unit": None}
    assert "docs/spec/_capabilities.yaml" in data["read"]
    assert any("--kind routing" in cmd for cmd in data["do"])
    assert (builder.change_dir / "change.yaml").read_text(encoding="utf-8") == before


def test_next_analyze_wide_still_one_slice(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(
        tmp_path, change_id="CHG-056", title="Wide serial"
    ).step_intake(claims=["CR-001", "CR-002"])
    builder._core_advance("intake")
    routing = {
        "change": builder.change_id,
        "claims": {
            "CR-001": {"primary_capability": "billing.invoices", "confidence": "high"},
            "CR-002": {"primary_capability": "system.core", "confidence": "high"},
        },
    }
    (builder.change_dir / "routing.yaml").write_text(yaml.safe_dump(routing), encoding="utf-8")
    ctx = gates.Ctx(builder.change_dir)
    # One write at a time: the first capability without a slice, by name.
    with gates._judged(ctx):
        answer = gates._analyzed_slices(ctx)
    assert answer is not None and answer.unit == "billing.invoices"
    assert "identity billing.invoices" in answer.instruction


def test_next_human_analyze_routing_names_one_write(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-057", title="Human routing").step_intake()
    builder._core_advance("intake")
    ret = main(["next", str(builder.change_dir), "--human"])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert "requirement: analyzed.routing (worker)" in out
    assert "advance" not in out
    assert "read: docs/spec/**" not in out
    assert "read: docs/spec/_capabilities.yaml" in out


def test_next_analyze_coverage_is_the_cores(tmp_path: Path, repo_root: Path):
    """`deltafuse coverage` is the Core's own requirement now (3.4 П9): once routing and the slices
    hold, nothing is left for the Worker but `done`, which records the gate and writes coverage."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-063", title="Human coverage").step_intake()
    builder._core_advance("intake")
    routing = {
        "change": builder.change_id,
        "claims": {"CR-001": {"primary_capability": "system.core", "confidence": "high"}},
    }
    (builder.change_dir / "routing.yaml").write_text(yaml.safe_dump(routing), encoding="utf-8")
    slices = builder.change_dir / "slices"
    slices.mkdir(exist_ok=True)
    (slices / "system.core.md").write_text(
        "---\n"
        "id: system.core\n"
        f"change: {builder.change_id}\n"
        "title: Core\n"
        "primary_capability: system.core\n"
        "spec_refs: [docs/spec/core.md#REQ-01]\n"
        "claims: [CR-001]\n"
        "---\n",
        encoding="utf-8",
    )
    ctx = gates.Ctx(builder.change_dir)
    analyzed = [a for a in gates.gate_answers(ctx, "analyzed", prefix=False) if not a.ok]
    assert [a.id for a in analyzed] == []  # every requirement of Analyze holds, coverage derives
    own = [r for r in gates.TABLE["analyzed"] if not r.id.endswith(gates.LEASH_REQUIREMENTS)]
    assert own[-1].id == "analyzed.coverage"
    assert own[-1].owner == "core"


def test_next_json_blocked_decision_has_halt_choices(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-070", title="Halt").step_intake()
    _write_proposed_dec(tmp_path, "CHG-070", title="Use Redis")

    ret = main(["next", str(tmp_path), "--json"])
    out, _ = capsys.readouterr()
    assert ret == 1
    data = json.loads(out)
    assert data["requirement"]["owner"] == "human"
    assert data["do"] == []
    assert data["halt"]["kind"] == "decision"
    labels = [row["label"] for row in data["halt"]["choices"]]
    assert any("Accept DEC-0001" in label and "Use Redis" in label for label in labels)
    assert any("Reject DEC-0001" in label for label in labels)
    assert any(row["id"] == "inspect" and row["command"] is None for row in data["halt"]["choices"])
    assert any("deltafuse decide" in (row["command"] or "") for row in data["halt"]["choices"])


def _set_task_status(builder: MockChangeBuilder, status: str, task_id: str = "TASK-001") -> None:
    task_file = builder.change_dir / "tasks" / f"{task_id}.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["status"] = status
    task_file.write_text(
        f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}",
        encoding="utf-8",
    )


def _decomposed(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Phases").step_through_decompose()


def test_next_declared_tasks_close_the_declare_gate_first(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T081038Z: every task declared, the Change still at
    'decomposed' - reading task statuses alone sent the Worker to implement
    with the declaring gate closed. Now the gate table answers: every Red holds,
    so the Worker records the gate (`done`) before Implement."""
    builder = _decomposed(tmp_path, repo_root, "CHG-041").step_declare()
    data, code = _next(tmp_path)
    assert code == 0
    assert data["gate"] == "declared" and data["skill"] == "declare"
    assert data["requirement"] is None
    assert data["do"] == [f"deltafuse done {builder.change_dir.relative_to(tmp_path).as_posix()}"]


def test_next_task_ahead_of_its_change_is_declared_not_verified(tmp_path: Path, repo_root: Path):
    """The same run: tasks 'implemented' with the Change at 'decomposed' were routed to
    verify. A status written by hand moves nothing now (3.4 П9): with no Red the task is
    still to be declared."""
    builder = _decomposed(tmp_path, repo_root, "CHG-042")
    _set_task_status(builder, "implemented")
    data, _ = _next(tmp_path)
    # 3.4 П9: a task holds no status - one written by hand moves the task nowhere: Declare is still the
    # step. 3.4 П10: the edit of a task past Decompose is a hand edit the human undoes.
    assert data["skill"] == "declare" and data["requirement"]["id"] == "open.package"
    assert data["halt"]["kind"] == "blocked" and "TASK-001.md was written by hand" in data["instruction"], data


def test_next_implemented_tasks_close_the_implemented_gate_before_verify(
    tmp_path: Path, repo_root: Path
):
    builder = _decomposed(tmp_path, repo_root, "CHG-043").step_declare().step_implement()
    # step_implement records `implemented` too; read the Change as it was before that gate.
    rows = [r for r in gates.fold(builder.change_dir).rows if (r.get("act") or {}).get("gate") != "implemented"]
    ctx = gates.Ctx(builder.change_dir, state=gates.fold_rows(rows, "CHG-043"))
    assert ctx.state.current == "implemented"
    assert gates.first_unmet(ctx) is None  # every task is green: `done` records the gate, not Verify


@pytest.mark.parametrize("status", ["pending", "declared", "implemented"])
def test_next_keeps_decompose_until_the_decomposed_gate_passes(
    tmp_path: Path, repo_root: Path, status: str
):
    """q0 run 20260921T121031Z: decompose wrote task files that failed the
    decomposed gate (no `change`, no `slice`, `kind: code`), and `next` sent
    the Worker to declare, where it could not fix them - twenty minutes of
    loop. Until that gate is recorded the step stays Decompose."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-044", title="Early tasks")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    tasks = builder.change_dir / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    (tasks / "TASK-001.md").write_text(
        f"---\nid: TASK-001\nkind: code\nstatus: {status}\n---\n# TASK-001\n",
        encoding="utf-8",
    )
    data, code = _next(tmp_path)
    assert code == 0
    assert data["skill"] == "decompose" and data["gate"] == "decomposed"
    assert data["errors"]  # the task file's own faults, for Decompose to fix
    assert any("TASK-001" in e for e in data["errors"])


def test_an_intake_note_taken_in_by_an_archived_change_is_not_pending(tmp_path: Path, repo_root: Path, capsys):
    """q0 run M03 20260921T215701Z: after CHG-001 converged and was archived,
    `next` offered its intake note again and the Worker opened CHG-002 from the
    same request."""
    from deltafuse.core.queue import intake_sources_pending

    install(target_dir=tmp_path, framework_root=repo_root)
    note = tmp_path / "docs" / "intake" / "M03-adversarial.md"
    note.write_text("# Request\n- CR-001: something\n", encoding="utf-8")
    assert intake_sources_pending(tmp_path)
    data, code = _next(tmp_path)
    assert code == 0 and data["intake_pending"] is True and data["halt"] is None

    archived = tmp_path / "docs" / "archive" / "changes" / "2026-09-22-CHG-001-x"
    archived.mkdir(parents=True)
    (archived / "change.yaml").write_text(
        yaml.safe_dump({"id": "CHG-001-x", "status": "archived",
                        "source": {"request": "request.md", "intake_refs": ["docs/intake/M03-adversarial.md"]}}),
        encoding="utf-8",
    )
    assert not intake_sources_pending(tmp_path)
    assert main(["next", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr()[0])
    assert data["halt"]["kind"] == "done"

    (tmp_path / "docs" / "intake" / "another.md").write_text("# New request\n", encoding="utf-8")
    assert intake_sources_pending(tmp_path)


def test_next_names_the_skill_file_so_the_worker_does_not_guess(tmp_path: Path, repo_root: Path):
    """gemma-4-26b-a4b on M01 (2026-09-22) read `docs/skills`: it had the
    skill's name and no path, and the guess counted against T6."""
    from deltafuse.core.queue import skill_file

    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-820", title="Skill path").step_intake()
    data, _ = _next(tmp_path)
    assert data["skill"]
    assert data["skill_path"] == f".agents/skills/{data['skill']}/SKILL.md"
    assert (tmp_path / data["skill_path"]).is_file()
    assert skill_file(tmp_path, "nosuchskill") is None


@pytest.mark.parametrize(
    "content, problem",
    [
        ("---\nchange: CHG-001\n---\n", "not valid YAML"),
        ("- just\n- a list\n", "not a YAML mapping"),
        # cls-g31s3-m02: valid YAML rewritten by hand, `change:` in place of `id:`.
        ("change: CHG-001\nroute: code\n", "no valid Change id"),
    ],
)
def test_a_hand_broken_change_yaml_halts_instead_of_reading_as_done(
    tmp_path: Path, repo_root: Path, content: str, problem: str
):
    """cls-g31s-m02 (2026-10-04): the Worker rewrote change.yaml as two YAML documents and
    `deltafuse next` answered "No ready work" with nothing blocked."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-001", title="Broken").step_intake()
    (builder.change_dir / "change.yaml").write_text(content, encoding="utf-8")

    data, code = _next(tmp_path)
    assert code == 1
    assert data["requirement"] == {"id": "open.change", "owner": "human", "unit": None}
    reason = data["instruction"]
    assert "change.yaml is broken" in reason and problem in reason
    assert "restores it from version control" in reason
    assert data["halt"]["kind"] == "blocked"
