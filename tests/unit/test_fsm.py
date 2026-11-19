import pytest
from pathlib import Path
import shutil
import yaml
from deltafuse.core.fsm import (
    validate_change_package,
    check_gate,
    can_transition,
    missing_analyze_artifacts,
    VALID_CHANGE_STATUSES,
)
from deltafuse.core.evidence import write_stamped_evidence
from deltafuse.core.installer import install
from deltafuse.core.frontmatter import parse_frontmatter
from tests.fixtures.change_builder import MockChangeBuilder


def test_validate_empty_directory(tmp_path: Path):
    errors = validate_change_package(tmp_path)
    assert any("Missing required change.yaml" in e for e in errors)


def test_check_gate_lifecycle(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    change_dir = tmp_path / "docs" / "changes" / "CHG-001-test"
    change_dir.mkdir(parents=True)

    # 1. Intake state
    assert len(check_gate(change_dir, "intake")) > 0

    (change_dir / "request.md").write_text("# Request\nCR-001: Implement feature", encoding="utf-8")
    change_yaml_content = (
        "schema_version: 3\n"
        "id: CHG-001\n"
        "title: Test change\n"
        "status: normalized\n"
        "framework:\n"
        "  version: 2.0.0\n"
        f"  content_hash: {yaml.safe_load((tmp_path / '.deltafuse' / 'lock.yaml').read_text(encoding='utf-8'))['framework']['content_hash']}\n"
        "intent: feature\n"
        "risk: low\n"
        "source:\n"
        "  request: request.md\n"
        "  intake_refs: []\n"
        "deltas: []\n"
        "slices: []\n"
        "decisions: []\n"
        "tasks: []\n"
        "verification: null\n"
    )
    (change_dir / "change.yaml").write_text(change_yaml_content, encoding="utf-8")

    assert check_gate(change_dir, "intake") == []
    assert len(check_gate(change_dir, "analyzed")) > 0


def test_fsm_canonical_statuses_and_transitions():
    assert len(VALID_CHANGE_STATUSES) == 18
    assert "specification-proposed" in VALID_CHANGE_STATUSES
    assert "blocked-on-decision" in VALID_CHANGE_STATUSES

    # Canonical transitions
    assert can_transition("normalized", "analyzing")
    assert can_transition("analyzing", "blocked-on-decision")
    assert can_transition("blocked-on-decision", "analyzing")
    assert can_transition("analyzing", "analyzed")
    assert can_transition("analyzed", "specification-proposed")
    # The bug path is analyzed -> decomposed (00c9160). The older shortcut
    # analyzed -> declaring stayed in the table with no command able to take
    # it, and it made `declared` reachable without decompose (removed
    # 2026-09-23).
    assert can_transition("analyzed", "decomposed")
    assert not can_transition("analyzed", "declaring")
    assert can_transition("specification-proposed", "specified")
    assert can_transition("specified", "decomposed")
    assert can_transition("decomposed", "declaring")
    assert can_transition("declaring", "declared")
    assert can_transition("declared", "implementing")
    assert can_transition("implementing", "implemented")
    assert can_transition("implemented", "verifying")
    assert can_transition("verifying", "converged")
    assert can_transition("converged", "archived")

    # Terminal transitions
    assert can_transition("normalized", "rejected")
    assert can_transition("normalized", "duplicate")
    assert can_transition("declaring", "not-reproduced")

    # Forbidden transitions
    assert not can_transition("normalized", "converged")
    assert not can_transition("decomposed", "converged")
    assert not can_transition("archived", "analyzing")
    assert not can_transition("rejected", "normalized")


def test_decision_blocking_gate(tmp_path: Path, repo_root: Path):
    """Verifies that an unresolved proposed decision blocks the analyzed/specified gate."""
    install(target_dir=tmp_path, framework_root=repo_root)
    change_dir = tmp_path / "docs" / "changes" / "CHG-001-test"
    change_dir.mkdir(parents=True)
    (change_dir / "request.md").write_text("# Request\nCR-001: Implement feature", encoding="utf-8")
    (change_dir / "routing.yaml").write_text(yaml.safe_dump({"change": "CHG-001", "claims": {"CR-001": {"summary": "S", "primary_capability": "system.core", "confidence": "high"}}}), encoding="utf-8")
    (change_dir / "coverage.yaml").write_text(yaml.safe_dump({"change": "CHG-001", "claims": {"CR-001": {"slice": "SLICE-01", "status": "pending"}}}), encoding="utf-8")
    slices_dir = change_dir / "slices"
    slices_dir.mkdir(parents=True)
    (slices_dir / "SLICE-01.md").write_text(
        "---\nid: SLICE-01\nchange: CHG-001\ntitle: S\nstatus: draft\nprimary_capability: c\nclaims: [CR-001]\n---\n# S\n",
        encoding="utf-8"
    )
    change_yaml = {
        "schema_version": 3,
        "id": "CHG-001",
        "title": "Test change",
        "status": "analyzed",
        "framework": {"version": "2.0.0", "content_hash": yaml.safe_load((tmp_path / ".deltafuse" / "lock.yaml").read_text(encoding="utf-8"))["framework"]["content_hash"]},
        "source": {"request": "request.md"},
        "analysis": {"routing": "routing.yaml", "summary": "analysis.md"},
        "deltas": [], "slices": [{"id": "SLICE-01", "status": "draft", "file": "slices/SLICE-01.md"}],
        "decisions": [], "tasks": []
    }
    (change_dir / "change.yaml").write_text(yaml.safe_dump(change_yaml), encoding="utf-8")

    # Create a proposed decision in docs/decisions
    dec_file = tmp_path / "docs" / "decisions" / "DEC-0001-db-choice.md"
    dec_file.write_text(
        "---\n"
        "id: DEC-0001\n"
        "title: DB Choice\n"
        "kind: architecture\n"
        "status: proposed\n"
        "owner: ghost\n"
        "change: CHG-001\n"
        "affects: {capabilities: [system.core], spec_refs: []}\n"
        "---\n# Decision details\n",
        encoding="utf-8"
    )

    errs = check_gate(change_dir, "analyzed")
    assert any("'proposed' status" in e and "DEC-0001" in e for e in errs)

    dec_file.write_text(
        "---\n"
        "id: DEC-0001\n"
        "title: DB Choice\n"
        "kind: architecture\n"
        "status: accepted\n"
        "owner: human\n"
        "change: CHG-001\n"
        "affects: {capabilities: [system.core], spec_refs: []}\n"
        "---\n# Decision details\n",
        encoding="utf-8"
    )
    forged = check_gate(change_dir, "analyzed")
    assert any("without deltafuse decide" in e for e in forged)

    dec_file.write_text(
        "---\n"
        "id: DEC-0001\n"
        "title: DB Choice\n"
        "kind: architecture\n"
        "status: proposed\n"
        "owner: ghost\n"
        "change: CHG-001\n"
        "affects: {capabilities: [system.core], spec_refs: []}\n"
        "---\n# Decision details\n",
        encoding="utf-8"
    )
    from deltafuse.core.decide import apply_decision

    apply_decision(tmp_path, status="accepted", decision="DEC-0001")
    assert not any("blocked-on-decision" in e for e in check_gate(change_dir, "analyzed"))
    assert not any("without deltafuse decide" in e for e in check_gate(change_dir, "analyzed"))


def test_task_design_ref_validation(tmp_path: Path, repo_root: Path):
    from tests.fixtures.change_builder import MockChangeBuilder
    from deltafuse.core.frontmatter import parse_frontmatter
    from deltafuse.core.installer import install

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-005", title="Design Ref Test")
        .step_through_decompose()
    )
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["design_ref"] = "docs/decisions/DEC-0005-missing.md"
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")

    # 1. Nonexistent DEC file
    errs = validate_change_package(builder.change_dir)
    assert any("Referenced decision record does not exist" in e for e in errs)

    # 2. DEC file in proposed status
    dec_file = tmp_path / "docs" / "decisions" / "DEC-0005-missing.md"
    dec_file.parent.mkdir(parents=True, exist_ok=True)
    dec_file.write_text(
        "---\nid: DEC-0005\ntitle: D\nkind: architecture\nstatus: proposed\nowner: ghost\nchange: CHG-005\naffects: {capabilities: [c], spec_refs: []}\n---\n# D\n",
        encoding="utf-8"
    )
    errs = validate_change_package(builder.change_dir)
    assert any("must be 'accepted'" in e for e in errs)

    from deltafuse.core.decide import apply_decision

    apply_decision(tmp_path, status="accepted", decision="DEC-0005")
    errs = validate_change_package(builder.change_dir)
    assert not any("Referenced decision" in e for e in errs)
    assert not any("without deltafuse decide" in e for e in errs)


def _write_security_ratelimit_catalog(root: Path) -> None:
    catalog = {
        "schema_version": 3,
        "domains": {
            "security": {
                "summary": "Security controls",
                "capabilities": {
                    "ratelimit": {
                        "summary": "Token bucket limiter",
                        "spec": ["docs/spec/security/ratelimit.md"],
                    }
                },
            }
        },
    }
    (root / "docs" / "spec" / "_capabilities.yaml").write_text(
        yaml.safe_dump(catalog, sort_keys=False), encoding="utf-8"
    )


def _write_ratelimit_spec(root: Path) -> None:
    spec = root / "docs" / "spec" / "security" / "ratelimit.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Rate limit\n## REQ-RL-01\nLimiter MUST initialize a token bucket.\n", encoding="utf-8")


def _set_slice_capability(
    change_dir: Path,
    capability: str,
    spec_refs: list[str] | None = None,
    slice_id: str = "SLICE-01",
) -> None:
    slice_file = change_dir / "slices" / f"{slice_id}.md"
    meta, body = parse_frontmatter(slice_file.read_text(encoding="utf-8"))
    meta["primary_capability"] = capability
    if spec_refs is not None:
        meta["spec_refs"] = spec_refs
    slice_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")


def test_specified_rejects_missing_live_spec_and_invalid_catalog(tmp_path: Path, repo_root: Path):
    """F-010 / S01: spec-delta alone is not enough without ratelimit.md and a valid catalog."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-010", title="S01 vacuous specify")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    _set_slice_capability(builder.change_dir, "security.ratelimit", spec_refs=[])
    (tmp_path / "docs" / "spec" / "_capabilities.yaml").write_text(
        "schema_version: 3\n"
        "domains:\n"
        "  rate-limiter:\n"
        "    capabilities:\n"
        "      token-bucket:\n"
        "        requirements: [CR-001]\n",
        encoding="utf-8",
    )
    errs = check_gate(builder.change_dir, "specified")
    assert any("docs/spec/_capabilities.yaml" in e for e in errs)
    assert not (tmp_path / "docs" / "spec" / "security" / "ratelimit.md").is_file()
    assert any("Capability 'security.ratelimit'" in e or "must be a mapping" in e
               or "required" in e.lower() or "summary" in e or "spec" in e for e in errs)


def test_specified_accepts_live_spec_and_catalog_without_code(tmp_path: Path, repo_root: Path):
    """Specified must not require product code; live spec + catalog is enough."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-011", title="Live specify")
        .step_intake()
        .step_analyze()
    )
    builder._core_advance("analyzed")
    _write_ratelimit_spec(tmp_path)
    _write_security_ratelimit_catalog(tmp_path)
    _set_slice_capability(
        builder.change_dir,
        "security.ratelimit",
        spec_refs=["docs/spec/security/ratelimit.md#REQ-RL-01"],
    )
    spec_delta = (
        "---\n"
        f"change: {builder.change_id}\n"
        "status: proposed\n"
        "slices: [SLICE-01]\n"
        "added: [docs/spec/security/ratelimit.md#REQ-RL-01]\n"
        "modified: []\n"
        "removed: []\n"
        "---\n\n# Spec Delta\n"
    )
    (builder.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
    # The Core order: the Worker proposes, then the human answers the gate.
    builder._update_change_yaml({"status": "specification-proposed"})
    from deltafuse.core.decide import apply_decision

    apply_decision(builder.change_dir, status="accepted", spec=True)
    assert check_gate(builder.change_dir, "specified") == []
    assert not (tmp_path / "src" / "ratelimit" / "limiter.py").exists()


def test_specified_rejects_spec_delta_outside_slice_refs(tmp_path: Path, repo_root: Path):
    """AN-003: spec-delta added/modified must stay inside slice spec_refs."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-076", title="Outside slice spec")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    _write_ratelimit_spec(tmp_path)
    spec_delta = (
        "---\n"
        f"change: {builder.change_id}\n"
        "status: proposed\n"
        "slices: [SLICE-01]\n"
        "added: [docs/spec/security/ratelimit.md#REQ-RL-01]\n"
        "modified: []\n"
        "removed: []\n"
        "---\n\n# Spec Delta\n"
    )
    (builder.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
    errs = check_gate(builder.change_dir, "specified")
    assert any("outside slice spec_refs" in e for e in errs)


def test_specified_none_requires_existing_anchors(tmp_path: Path, repo_root: Path):
    """S03: requirement_delta none is only valid with exact live spec_refs."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-012", title="Unchanged spec")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    # step_specify already ran the Human Gate; a second acceptance is not a
    # second click the Core will record (F6).
    assert check_gate(builder.change_dir, "specified") == []

    _set_slice_capability(builder.change_dir, "system.core", spec_refs=["docs/spec/core.md"])
    errs = check_gate(builder.change_dir, "specified")
    assert any("must include an existing anchor" in e for e in errs)


def test_specified_rejects_normalized_status(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-013", title="Status still normalized")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    cfile = builder.change_dir / "change.yaml"
    cdata = yaml.safe_load(cfile.read_text(encoding="utf-8"))
    cdata["status"] = "normalized"
    cfile.write_text(yaml.safe_dump(cdata, sort_keys=False), encoding="utf-8")
    # 3.4 П9: the gate reads the records, not change.yaml's status: the hand-set one changes nothing.
    assert check_gate(builder.change_dir, "specified") == []


def test_specified_rejects_missing_usage_stats_file(tmp_path: Path, repo_root: Path):
    """F-010 / S05: catalog pointing at usage_stats.md fails specified if the file is absent."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-014", title="S05 missing stats spec")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    catalog = {
        "schema_version": 3,
        "domains": {
            "monitoring": {
                "summary": "Usage monitoring",
                "capabilities": {
                    "usage_stats": {
                        "summary": "Per-key usage statistics",
                        "spec": ["docs/spec/monitoring/usage_stats.md"],
                    }
                },
            }
        },
    }
    (tmp_path / "docs" / "spec" / "_capabilities.yaml").write_text(
        yaml.safe_dump(catalog, sort_keys=False), encoding="utf-8"
    )
    _set_slice_capability(
        builder.change_dir,
        "monitoring.usage_stats",
        spec_refs=["docs/spec/monitoring/usage_stats.md#REQ-US-01"],
    )
    spec_delta = (
        "---\n"
        f"change: {builder.change_id}\n"
        "status: proposed\n"
        "slices: [SLICE-01]\n"
        "added: [docs/spec/monitoring/usage_stats.md#REQ-US-01]\n"
        "modified: []\n"
        "removed: []\n"
        "---\n\n# Spec Delta\n"
    )
    (builder.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
    errs = check_gate(builder.change_dir, "specified")
    assert any("usage_stats.md" in e and "does not exist" in e for e in errs)


def test_targeting_from_analyzed_skips_specify(tmp_path: Path, repo_root: Path):
    """AB-06 S04: declaring does not require spec-delta or the specified gate."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-015", title="Bugfix no specify")
        .step_intake(intent="bugfix")  # only a bugfix skips Specify (audit 2026-11, FL-1)
        .step_analyze()
        .step_decompose()
        .step_declare()
    )
    assert not (builder.change_dir / "spec-delta.md").is_file()
    assert check_gate(builder.change_dir, "declaring") == []


def test_targeting_accepts_already_green(tmp_path: Path, repo_root: Path):
    """F-009: public oracle already passing is already-green, not manufactured Red."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-016", title="Already green lift")
        .step_through_decompose()
        .step_declare()
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_task-001.py").write_text(
        "def test_penalty_lifts_after_window():\n    assert True\n",
        encoding="utf-8",
    )
    red = yaml.safe_load((builder.change_dir / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    red["exit_code"] = 0
    red["result"] = "already-green"
    red["summary"] = "Public oracle already passes; lift is present from TASK-001"
    red["changed_paths"] = ["tests/test_task-001.py"]
    write_stamped_evidence(
        builder.change_dir / "evidence" / "red" / "TASK-001.yaml",
        red,
        tmp_path,
    )
    # 3.4 П9: the Red stands; the task still promises a delta, which the human settles.
    errors = check_gate(builder.change_dir, "declaring")
    assert len(errors) == 1 and "declared.contradiction (TASK-001)" in errors[0], errors


def test_already_green_red_cannot_carry_the_implemented_gate(
    tmp_path: Path, repo_root: Path
):
    """F2: an already-green Red proves no delta, so there is nothing for Green to
    have turned green - `green_covers_red` matches Red's `tests.failed`, which is
    empty here, and the whole lifecycle closed on a product nobody modified."""
    import sys

    from deltafuse.core.evidence import run_evidence
    from deltafuse.core.transitions import set_artifact_status

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-101", title="Already green lift")
        .step_through_decompose()
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    # The spec says cooldown() MUST be >= 30; the product returns 0 and the
    # oracle the Worker wrote asserts >= 0, so it passes on unchanged code.
    (tests_dir / "test_task-001.py").write_text(
        "def test_cooldown_window():\n    cooldown = 0\n    assert cooldown >= 0\n",
        encoding="utf-8",
    )
    # pytest, not `python <file>`: a bare interpreter is refused where the tests are pytest tests.
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "tests/test_task-001.py"]

    red = run_evidence(
        builder.change_dir,
        phase="red",
        task="TASK-001",
        argv=argv,
        changed_paths=["tests/test_task-001.py"],
    )
    assert red.payload["result"] == "already-green"
    set_artifact_status(builder.change_dir, status="declared", task_id="TASK-001")
    builder._core_advance("declaring")
    # Declare's own gate accepts the observation - a legal Declare outcome (docs/workflow.md), just
    # a stopping one: 3.4 П9 names the stop, the human's contradiction to settle.
    errors = check_gate(builder.change_dir, "declaring")
    assert len(errors) == 1 and "declared.contradiction (TASK-001)" in errors[0], errors

    run_evidence(
        builder.change_dir,
        phase="green",
        task="TASK-001",
        argv=argv,
        changed_paths=["tests/test_task-001.py"],
    )
    run_evidence(
        builder.change_dir,
        phase="regression",
        task="TASK-001",
        argv=argv,
        changed_paths=["tests/test_task-001.py"],
    )
    set_artifact_status(builder.change_dir, status="implemented", task_id="TASK-001")

    errors = check_gate(builder.change_dir, "implemented")
    assert any("already-green" in e for e in errors), errors


def test_converged_gate_reads_the_verification_verdict(tmp_path: Path, repo_root: Path):
    """F3: verification.md is hand-written prose that structural_kind excludes, so
    the converged gate asked only `.is_file()`. A file recording a gap - the very
    thing verify/SKILL.md says must stop the Change - closed the gate it was
    telling the Core not to close."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-103", title="Gap verdict")
        .step_through_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    ver_file = builder.change_dir / "verification.md"
    assert check_gate(builder.change_dir, "converged") == []

    ver_file.write_text(
        "# Change Verification\n\n- Outcome: `test-gap`\n\n"
        "TASK-001 has no regression evidence. Do not converge.\n",
        encoding="utf-8",
    )
    errs = check_gate(builder.change_dir, "converged")
    assert any("test-gap" in e for e in errs), errs

    # The template's own placeholder line is not a verdict.
    ver_file.write_text(
        "# Change Verification\n\n"
        "- Outcome: `converged | tasks-missing | spec-gap | test-gap`\n",
        encoding="utf-8",
    )
    errs = check_gate(builder.change_dir, "converged")
    assert any("is not one of" in e for e in errs), errs

    # Neither is prose with no outcome line at all.
    ver_file.write_text("# Verification\nAll claims verified.\n", encoding="utf-8")
    errs = check_gate(builder.change_dir, "converged")
    assert any("records no outcome" in e for e in errs), errs


def test_targeting_rejects_import_error_red(tmp_path: Path, repo_root: Path):
    """TEST-004: ImportError is not authentic Red even if labeled expected-failure."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-026", title="Import red")
        .step_through_decompose()
        .step_declare()
    )
    red_file = builder.change_dir / "evidence" / "red" / "TASK-001.yaml"
    red = yaml.safe_load(red_file.read_text(encoding="utf-8"))
    red["failure_category"] = "import-error"
    red["summary"] = "ModuleNotFoundError"
    write_stamped_evidence(red_file, red, tmp_path)
    errs = check_gate(builder.change_dir, "declaring")
    assert any("behavioral-mismatch" in e for e in errs)


def test_targeting_rejects_private_red_test(tmp_path: Path, repo_root: Path):
    """F-009: Red tests must not poke _-prefixed product internals."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-017", title="Private red")
        .step_through_decompose()
        .step_declare()
    )
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_task-001.py").write_text(
        "def test_penalty_lifts_after_window(limiter):\n"
        "    limiter._blocked_until['u'] = 0.0\n"
        "    assert limiter.consume('u', 1) is True\n",
        encoding="utf-8",
    )
    red_file = builder.change_dir / "evidence" / "red" / "TASK-001.yaml"
    red = yaml.safe_load(red_file.read_text(encoding="utf-8"))
    red["changed_paths"] = ["tests/test_task-001.py"]
    write_stamped_evidence(red_file, red, tmp_path)
    errs = check_gate(builder.change_dir, "declaring")
    assert any("private symbols" in e for e in errs)


def test_implemented_rejects_stale_green_after_spec_change(tmp_path: Path, repo_root: Path):
    """F-006 / RM-006: old green yaml must not pass after docs/spec changes."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-018", title="Stale green")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    assert check_gate(builder.change_dir, "implemented") == []

    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-STALE\n", encoding="utf-8")
    errs = check_gate(builder.change_dir, "implemented")
    assert any("implemented.current (TASK-001)" in e and "record it again on the current tree" in e for e in errs), errs

    from deltafuse.core.manifest import base_revision as compute_product_baseline_revision
    fresh = compute_product_baseline_revision(tmp_path)
    for rel in ("green/TASK-001.yaml", "regression/TASK-001.yaml"):
        ev_file = builder.change_dir / "evidence" / rel
        data = yaml.safe_load(ev_file.read_text(encoding="utf-8"))
        data["base_revision"] = fresh
        write_stamped_evidence(ev_file, data, tmp_path)
    assert check_gate(builder.change_dir, "implemented") == []


def _restamp_evidence(change_dir: Path, repo_root: Path) -> None:
    from deltafuse.core.manifest import base_revision as compute_product_baseline_revision

    fresh = compute_product_baseline_revision(repo_root)
    evidence_dir = change_dir / "evidence"
    if not evidence_dir.is_dir():
        return
    for ev_file in evidence_dir.rglob("*.yaml"):
        data = yaml.safe_load(ev_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("phase") in {"green", "regression", "verification"}:
            data["base_revision"] = fresh
            write_stamped_evidence(ev_file, data, repo_root)


def _write_ops_spec_delta(
    change_dir: Path,
    change_id: str,
    *,
    added: list[str] | None = None,
    modified: list[str] | None = None,
    removed: list[str] | None = None,
) -> None:
    spec_delta = (
        "---\n"
        f"change: {change_id}\n"
        "status: accepted\n"
        "slices: [SLICE-01]\n"
        f"added: {added or []}\n"
        f"modified: {modified or []}\n"
        f"removed: {removed or []}\n"
        "---\n\n# Spec Delta\n"
    )
    delta = change_dir / "spec-delta.md"
    delta.write_text(spec_delta, encoding="utf-8")
    # The receipt `deltafuse decide --spec --status accepted` records: converged needs the
    # specification the human accepted (df-gates #1).
    from deltafuse.core.receipts import content_digest
    from tests.fixtures.change_builder import record

    root = change_dir.parent.parent.parent
    # ... with the digests of the cited specification text, as R3 (FL-13) has it record them.
    from deltafuse.core.spec_acceptance import cited_spec_refs, section_digests

    record(change_dir, change_id, "decide",
           {"verdict": "spec", "status": "accepted", "id": change_id,
            "spec_sections": section_digests(root, cited_spec_refs(change_dir))},
           {delta.relative_to(root).as_posix(): content_digest(delta.read_bytes())}, by="human")


def test_converged_rejects_wiped_added_spec_after_specify(tmp_path: Path, repo_root: Path):
    """Q-008 / RM-008: deleting live spec after Specify must fail converged, not archive-merge."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-019", title="Wiped spec")
        .step_through_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    _write_ratelimit_spec(tmp_path)
    _write_ops_spec_delta(
        builder.change_dir,
        builder.change_id,
        added=["docs/spec/security/ratelimit.md#REQ-RL-01"],
    )
    _restamp_evidence(builder.change_dir, tmp_path)
    assert check_gate(builder.change_dir, "converged") == []

    (tmp_path / "docs" / "spec" / "security" / "ratelimit.md").unlink()
    _restamp_evidence(builder.change_dir, tmp_path)
    errs = check_gate(builder.change_dir, "converged")
    assert any(
        "Gate converged" in e and "added" in e and "ratelimit.md" in e for e in errs
    )


def test_converged_rejects_removed_spec_still_on_disk(tmp_path: Path, repo_root: Path):
    """RM-008: spec-delta removed must actually be gone from docs/spec."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-020", title="Removed still live")
        .step_through_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    legacy = tmp_path / "docs" / "spec" / "legacy.md"
    legacy.write_text("# Legacy\n## REQ-OLD\nRetired requirement.\n", encoding="utf-8")
    _write_ops_spec_delta(
        builder.change_dir,
        builder.change_id,
        removed=["docs/spec/legacy.md#REQ-OLD"],
    )
    _restamp_evidence(builder.change_dir, tmp_path)
    errs = check_gate(builder.change_dir, "converged")
    assert any("removed" in e and "still present" in e for e in errs)

    legacy.unlink()
    _restamp_evidence(builder.change_dir, tmp_path)
    assert check_gate(builder.change_dir, "converged") == []


def test_converged_without_spec_delta_skips_disk_check(tmp_path: Path, repo_root: Path):
    """S04: bugfix path may skip Specify; converged does not require spec-delta."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-021", title="Bugfix no specify")
        # The test is about the bugfix path, which the builder's default intent (feature) is
        # not: a feature without spec-delta.md no longer converges (df-gates #1). Intent is
        # Intake's - the gates read it from the intake receipt (audit 2026-11, FL-1).
        .step_intake(intent="bugfix")
        .step_analyze()
    )
    (
        builder.step_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    assert not (builder.change_dir / "spec-delta.md").is_file()
    assert check_gate(builder.change_dir, "converged") == []


def test_decomposed_rejects_task_without_budget(tmp_path: Path, repo_root: Path):
    """F-002 / RM-002: TASK without context_budget fails decomposed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-022", title="No budget").step_through_decompose()
    assert check_gate(builder.change_dir, "decomposed") == []
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    del meta["context_budget"]
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
    errs = check_gate(builder.change_dir, "decomposed")
    assert any("context_budget" in e for e in errs)


def test_decomposed_rejects_fifty_allowed_paths(tmp_path: Path, repo_root: Path):
    """F-002 / RM-002: 50 allowed_paths exceed max_files 24."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-023", title="Fifty files").step_through_decompose()
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    allowed = []
    for i in range(50):
        (src / f"f{i:02d}.py").write_text("x = 1\n", encoding="utf-8")
        allowed.append(f"src/f{i:02d}.py")
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["allowed_paths"] = allowed
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
    errs = check_gate(builder.change_dir, "decomposed")
    assert any("maximum allowed is 24" in e for e in errs)


def test_targeting_rejects_src_in_red_changed_paths(tmp_path: Path, repo_root: Path):
    """RM-002: Red evidence must not write src/** the task did not declare."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-024", title="Red writes src")
        .step_through_decompose()
        .step_declare()
    )
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["allowed_paths"] = ["tests/test_task-001.py"]
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
    red_file = builder.change_dir / "evidence" / "red" / "TASK-001.yaml"
    red = yaml.safe_load(red_file.read_text(encoding="utf-8"))
    red["changed_paths"] = ["src/core.py"]
    write_stamped_evidence(red_file, red, tmp_path)
    errs = check_gate(builder.change_dir, "declaring")
    assert any("outside the phase contract" in e and "src/core.py" in e for e in errs)


def test_declare_may_write_the_stub_its_task_declared(tmp_path: Path, repo_root: Path):
    """F8: on a compiled language the test cannot reference a symbol that does
    not exist yet, so Declare has to add the throwing stub - which is what
    declare/SKILL.md tells the Worker to do and what test_reports.py calls "the
    canonical Java red". The gate judged Red's changed_paths against
    phase_write_globs("declare") alone and never read the task declaration, so
    the stub was structurally impossible: no stub, no compilation, no Surefire
    report, and read_report's None made the Red a refused fixture-error."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-024-stub", title="Compiled Red stub")
        .step_through_decompose()
        .step_declare()
    )
    stub = "src/app/penalty.py"
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["allowed_paths"] = [stub, "tests/test_task-001.py"]
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")

    red_file = builder.change_dir / "evidence" / "red" / "TASK-001.yaml"
    red = yaml.safe_load(red_file.read_text(encoding="utf-8"))
    red["changed_paths"] = [stub, "tests/test_task-001.py"]
    write_stamped_evidence(red_file, red, tmp_path)

    errs = check_gate(builder.change_dir, "declaring")
    assert not any("outside the phase contract" in e for e in errs), errs

    # The declaration is what widens it: a product path the task did not declare
    # is still refused, and so is a path it forbids.
    red["changed_paths"] = [stub, "src/app/other.py"]
    write_stamped_evidence(red_file, red, tmp_path)
    errs = check_gate(builder.change_dir, "declaring")
    assert any("outside the phase contract" in e and "src/app/other.py" in e for e in errs)

    meta["forbidden_paths"] = [stub]
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
    red["changed_paths"] = [stub]
    write_stamped_evidence(red_file, red, tmp_path)
    errs = check_gate(builder.change_dir, "declaring")
    assert any("forbidden_paths" in e and stub in e for e in errs)


def test_analyzed_still_requires_routing_slices_coverage(tmp_path: Path, repo_root: Path):
    """RM-002 regression: Analyze still requires routing+slices+coverage."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-025", title="Analyze artifacts")
    builder.step_intake()
    errs = check_gate(builder.change_dir, "analyzed")
    assert any("routing.yaml is missing" in e for e in errs)
    builder.step_analyze()
    assert missing_analyze_artifacts(builder.change_dir) == []
    assert check_gate(builder.change_dir, "analyzed") == []


def test_analyze_gate_waits_for_the_full_set(tmp_path: Path, repo_root: Path):
    """RM-020: analyzed waits for routing, slices and coverage, one write at a time."""
    install(target_dir=tmp_path, framework_root=repo_root)

    builder = MockChangeBuilder(tmp_path, change_id="CHG-028", title="Narrow analyze")
    builder.step_intake()
    builder.step_analyze()
    (builder.change_dir / "coverage.yaml").unlink()
    slices = builder.change_dir / "slices"
    for slice_file in slices.glob("*.md"):
        slice_file.unlink()
    slices.rmdir()
    assert "routing.yaml" not in missing_analyze_artifacts(builder.change_dir)
    assert missing_analyze_artifacts(builder.change_dir) == ["slices/", "coverage.yaml"]
    errs = check_gate(builder.change_dir, "analyzed")
    assert any("analyzed.slices (system.core)" in e for e in errs), errs
    assert any("coverage cannot be derived" in e for e in errs), errs

    builder.step_analyze()
    assert check_gate(builder.change_dir, "analyzed") == []


def test_analyze_one_step_closes_analyzed(tmp_path: Path, repo_root: Path):
    """RM-020: the full Analyze set written in one step closes analyzed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-029", title="Wide analyze")
        .step_intake()
        .step_analyze()
    )
    assert missing_analyze_artifacts(builder.change_dir) == []
    assert check_gate(builder.change_dir, "analyzed") == []


def test_feature_analyzed_does_not_skip_specify(tmp_path: Path, repo_root: Path):
    """RM-020 / BM-01: Analyze does not skip Specify for a feature Change."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-030", title="Tiny feature")
        .step_intake()
        .step_analyze()
    )
    errs = check_gate(builder.change_dir, "specified")
    assert any("spec-delta.md is missing" in e for e in errs)


def test_auto_accept_decisions_does_not_bypass_human_gate(tmp_path: Path, repo_root: Path):
    """Q-007 flag in lock: auto_accept_decisions true still blocks proposed DEC."""
    install(target_dir=tmp_path, framework_root=repo_root)
    lock_path = tmp_path / ".deltafuse" / "lock.yaml"
    lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
    lock["workflow"]["auto_accept_decisions"] = True
    lock_path.write_text(yaml.safe_dump(lock, sort_keys=False), encoding="utf-8")
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-031", title="DEC still human")
        .step_intake()
        .step_analyze()
    )
    dec_file = tmp_path / "docs" / "decisions" / "DEC-0002-choice.md"
    dec_file.write_text(
        "---\n"
        "id: DEC-0002\n"
        "title: Choice\n"
        "kind: architecture\n"
        "status: proposed\n"
        "owner: ghost\n"
        "change: CHG-031\n"
        "affects: {capabilities: [system.core], spec_refs: []}\n"
        "---\n# Decision details\n",
        encoding="utf-8",
    )
    errs = check_gate(builder.change_dir, "analyzed")
    assert any("'proposed' status" in e and "DEC-0002" in e for e in errs)


def test_analyzed_accepts_o1_e1_claims(tmp_path: Path, repo_root: Path):
    """F-008 / RM-018: S02-style O1/E1 in request.md must not be orphans at analyzed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-027", title="S02 labels")
        .step_intake(claims=["O1", "E1"])
        .step_analyze()
    )
    from deltafuse.core.integrity import extract_claims_from_request
    request = (builder.change_dir / "request.md").read_text(encoding="utf-8")
    assert extract_claims_from_request(request) == ["O1", "E1"]
    assert check_gate(builder.change_dir, "analyzed") == []


def test_converged_accepts_cancelled_and_superseded_tasks(tmp_path: Path, repo_root: Path):
    """F-005 / RM-005: cancelled/superseded siblings do not block converged."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-026", title="Cancelled sibling")
        .step_intake()
        .step_analyze()
        .step_specify()
        .step_decompose(
            tasks=[
                {"id": "TASK-001", "slice": "SLICE-01", "depends_on": []},
                {"id": "TASK-002", "slice": "SLICE-01", "depends_on": ["TASK-001"]},
            ]
        )
        .step_declare()
        .step_implement()
        .step_verify()
    )
    # Closed as the Core records it - the human's cancel, the Core's supersede: a status set by
    # hand is no longer skipped (audit 2026-11, FL-3).
    builder.close_task("TASK-002", "cancelled")
    assert check_gate(builder.change_dir, "converged") == []

    builder.close_task("TASK-002", "superseded")
    assert check_gate(builder.change_dir, "converged") == []


def test_docs_route_targets_spec_without_src(tmp_path: Path, repo_root: Path):
    """RM-021 / S08b: docs route has no limiter.py or product pytest."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-032", title="Docs only", route="docs")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    assert check_gate(builder.change_dir, "specified") == []
    builder.step_decompose().step_declare()
    assert check_gate(builder.change_dir, "declaring") == []
    red = yaml.safe_load((builder.change_dir / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert red["changed_paths"] == ["docs/spec/core.md"]
    assert not (tmp_path / "src" / "ratelimit" / "limiter.py").exists()


def test_docs_route_rejects_src_allowed_paths(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-033", title="Docs forbids src", route="docs")
        .step_through_decompose()
    )
    task_file = builder.change_dir / "tasks" / "TASK-001.md"
    meta, body = parse_frontmatter(task_file.read_text(encoding="utf-8"))
    meta["allowed_paths"] = ["src/core.py"]
    task_file.write_text(f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}", encoding="utf-8")
    errs = validate_change_package(builder.change_dir)
    assert any("src/**" in e or "outside the phase contract" in e for e in errs)


def test_docs_route_implemented_without_product_regression(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-034", title="Docs green", route="docs")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    shutil.rmtree(builder.change_dir / "evidence" / "regression")
    assert check_gate(builder.change_dir, "implemented") == []


def test_code_route_still_requires_regression(tmp_path: Path, repo_root: Path):
    """RM-021: do not weaken Implement for code Changes."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-035", title="Code still pytest")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    shutil.rmtree(builder.change_dir / "evidence" / "regression")
    errs = check_gate(builder.change_dir, "implemented")
    assert any("implemented.regression (TASK-001)" in e for e in errs), errs


def test_ops_route_writes_ops_files_not_src(tmp_path: Path, repo_root: Path):
    """RM-021 / S08c: ops files, spec/src need not change."""
    install(target_dir=tmp_path, framework_root=repo_root)
    ops_dir = tmp_path / "docs" / "ops"
    ops_dir.mkdir(parents=True, exist_ok=True)
    (ops_dir / "runbook.md").write_text("# Runbook\nhostname: limiter-prod-02\n", encoding="utf-8")
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-036", title="Ops migrate", route="ops")
        .step_intake()
        .step_analyze()
        .step_specify()
    )
    assert check_gate(builder.change_dir, "specified") == []
    builder.step_decompose().step_declare()
    assert check_gate(builder.change_dir, "declaring") == []
    builder.step_implement()
    assert check_gate(builder.change_dir, "implemented") == []
    green = yaml.safe_load((builder.change_dir / "evidence" / "green" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert green["changed_paths"] == ["docs/ops/runbook.md"]
    assert not any(p.startswith("src/") for p in green["changed_paths"])


def test_missing_route_defaults_to_code(tmp_path: Path, repo_root: Path):
    """S02/S03: omit route; still a code Change."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-037", title="Default code")
        .step_intake()
        .step_analyze()
    )
    change = yaml.safe_load((builder.change_dir / "change.yaml").read_text(encoding="utf-8"))
    routing = yaml.safe_load((builder.change_dir / "routing.yaml").read_text(encoding="utf-8"))
    assert "route" not in change
    assert "route" not in routing
    from deltafuse.core.context import load_change_route
    route, errors = load_change_route(builder.change_dir)
    assert route == "code"
    assert errors == []
    assert check_gate(builder.change_dir, "analyzed") == []


def test_route_mismatch_is_error(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-038", title="Mismatch", route="docs")
        .step_intake()
        .step_analyze()
    )
    routing_file = builder.change_dir / "routing.yaml"
    routing = yaml.safe_load(routing_file.read_text(encoding="utf-8"))
    routing["route"] = "ops"
    routing_file.write_text(yaml.safe_dump(routing, sort_keys=False), encoding="utf-8")
    errs = validate_change_package(builder.change_dir)
    assert any("route mismatch" in e for e in errs)


def test_analyzed_ignores_routing_top_level_unknown_keys(tmp_path: Path, repo_root: Path):
    """RM-022 / AB-05: extra schema_version on routing.yaml does not fail analyzed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-039", title="Routing extra keys")
        .step_intake()
        .step_analyze()
    )
    routing_file = builder.change_dir / "routing.yaml"
    routing = yaml.safe_load(routing_file.read_text(encoding="utf-8"))
    routing["schema_version"] = 2
    routing["unexpected_key"] = "ok"
    routing_file.write_text(yaml.safe_dump(routing, sort_keys=False), encoding="utf-8")
    assert check_gate(builder.change_dir, "analyzed") == []


def test_analyzed_ignores_coverage_top_level_unknown_keys(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-064", title="Coverage extra keys")
        .step_intake()
        .step_analyze()
    )
    cov_file = builder.change_dir / "coverage.yaml"
    cov = yaml.safe_load(cov_file.read_text(encoding="utf-8"))
    cov["schema_version"] = 2
    cov["unexpected_key"] = "ok"
    cov_file.write_text(yaml.safe_dump(cov, sort_keys=False), encoding="utf-8")
    assert check_gate(builder.change_dir, "analyzed") == []


def test_analyzed_accepts_two_slice_files(tmp_path: Path, repo_root: Path):
    """RM-022 / AB-02: a two-capability Change writes SLICE-01 and SLICE-02."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-040", title="Multi-cap slices")
        .step_intake()
        .step_analyze(slices=["SLICE-01", "SLICE-02"])
    )
    assert (builder.change_dir / "slices" / "SLICE-01.md").is_file()
    assert (builder.change_dir / "slices" / "SLICE-02.md").is_file()
    assert check_gate(builder.change_dir, "analyzed") == []


def test_two_slices_do_not_satisfy_specified_without_live_spec(tmp_path: Path, repo_root: Path):
    """RM-022 regression: two slice files do not replace F-010 live spec."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-041", title="Two slices still need live spec")
        .step_intake()
        .step_analyze(slices=["SLICE-01", "SLICE-02"])
        .step_specify()
    )
    catalog = {
        "schema_version": 3,
        "domains": {
            "monitoring": {
                "summary": "Usage monitoring",
                "capabilities": {
                    "usage_stats": {
                        "summary": "Per-key usage statistics",
                        "spec": ["docs/spec/monitoring/usage_stats.md"],
                    }
                },
            }
        },
    }
    (tmp_path / "docs" / "spec" / "_capabilities.yaml").write_text(
        yaml.safe_dump(catalog, sort_keys=False), encoding="utf-8"
    )
    for slice_id in ("SLICE-01", "SLICE-02"):
        _set_slice_capability(
            builder.change_dir,
            "monitoring.usage_stats",
            spec_refs=["docs/spec/monitoring/usage_stats.md#REQ-US-01"],
            slice_id=slice_id,
        )
    spec_delta = (
        "---\n"
        f"change: {builder.change_id}\n"
        "status: proposed\n"
        "slices: [SLICE-01, SLICE-02]\n"
        "added: [docs/spec/monitoring/usage_stats.md#REQ-US-01]\n"
        "modified: []\n"
        "removed: []\n"
        "---\n\n# Spec Delta\n"
    )
    (builder.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
    errs = check_gate(builder.change_dir, "specified")
    assert any("usage_stats.md" in e and "does not exist" in e for e in errs)


def test_analyze_skill_does_not_freeze_single_slice(repo_root: Path):
    """RM-022 / AB-02: canonical skill must not freeze Analyze to one SLICE-01 file."""
    skill = (repo_root / "process" / "skills" / "analyze" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "Do not collapse a multi-capability Change into a single" in skill
    assert "analyze_pass" in skill
    assert "пиши только SLICE-01" not in skill
    assert "ONLY one file" not in skill


def test_analyzed_does_not_require_analysis_md(tmp_path: Path, repo_root: Path):
    """RM-030 / AB-04: analyzed is routing+slices+coverage; analysis.md is optional."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-042", title="No analysis summary")
        .step_intake()
        .step_analyze()
    )
    analysis = builder.change_dir / "analysis.md"
    analysis.unlink()
    assert not analysis.is_file()
    assert check_gate(builder.change_dir, "analyzed") == []


def test_analyze_skill_marks_analysis_md_optional(repo_root: Path):
    skill = (repo_root / "process" / "skills" / "analyze" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "`analysis.md` is optional" in skill


def _forbid(builder: MockChangeBuilder, forbidden: str) -> None:
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(
        task.read_text(encoding="utf-8").replace(
            "forbidden_paths: [src/secret.py]", f"forbidden_paths: {forbidden}"
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize("forbidden", ['[src/secret.py, "tests/**"]', '["tests/*"]'])
def test_decompose_refuses_forbidden_tests_on_code_route(
    tmp_path: Path, repo_root: Path, forbidden: str
):
    """q0 run 20260921T081038Z: a task forbade tests/**, so declare could not
    write its Red test, and it surfaced only at the declaring gate, where the
    Worker can no longer edit the task file."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-701", title="Forbidden tests")
        .step_through_decompose()
    )
    assert not any("forbidden_paths covers tests/**" in e for e in validate_change_package(builder.change_dir))
    _forbid(builder, forbidden)
    errors = validate_change_package(builder.change_dir)
    assert any("forbidden_paths covers tests/**" in e for e in errors)


def test_docs_route_may_forbid_tests(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-702", title="Docs forbid", route="docs")
        .step_through_decompose()
    )
    _forbid(builder, '[src/secret.py, "tests/**"]')
    errors = validate_change_package(builder.change_dir)
    assert not any("forbidden_paths covers tests/**" in e for e in errors)


def _two_tasks(tmp_path: Path, repo_root: Path, change_id: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return (
        MockChangeBuilder(tmp_path, change_id=change_id, title="Two tasks")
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


def test_declaring_gate_needs_every_task_declared(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T130115Z: the gate asked for any Red evidence file and
    closed with one task of three declared; the others could no longer be
    declared."""
    builder = _two_tasks(tmp_path, repo_root, "CHG-703").step_declare("TASK-001")
    errors = check_gate(builder.change_dir, "declaring")
    assert any("declared.red (TASK-002)" in e for e in errors), errors
    assert not any("TASK-001" in e for e in errors), errors

    builder.step_declare("TASK-002")
    assert not any("TASK-00" in e for e in check_gate(builder.change_dir, "declaring"))


def test_declaring_gate_skips_cancelled_tasks(tmp_path: Path, repo_root: Path):
    builder = _two_tasks(tmp_path, repo_root, "CHG-704").step_declare("TASK-001")
    # Cancelled as the human cancels it: a status set by hand is no longer skipped (FL-3).
    builder.close_task("TASK-002", "cancelled")
    assert not any("TASK-002" in e for e in check_gate(builder.change_dir, "declaring"))


def test_implemented_gate_needs_every_task_implemented(tmp_path: Path, repo_root: Path):
    """The same run: `check-gate implemented` read "passed" with two tasks
    still pending, and the Worker hand-wrote the Change status."""
    builder = _two_tasks(tmp_path, repo_root, "CHG-705").step_declare("TASK-001").step_declare("TASK-002")
    builder.step_implement("TASK-001")
    errors = check_gate(builder.change_dir, "implemented")
    assert any("implemented.green (TASK-002)" in e for e in errors), errors
    assert any("implemented.regression (TASK-002)" in e for e in errors), errors


def test_implemented_gate_names_unfinished_tasks_before_stale_evidence(tmp_path: Path, repo_root: Path):
    """q0 run 20260921T181306Z: with TASK-002 still to implement, the first
    error was TASK-001's stale evidence, and the Worker re-ran it instead of
    implementing TASK-002 - which then moved src again."""
    builder = _two_tasks(tmp_path, repo_root, "CHG-706").step_declare("TASK-001").step_declare("TASK-002")
    builder.step_implement("TASK-001")
    core = tmp_path / "src" / "core.py"
    core.parent.mkdir(parents=True, exist_ok=True)
    core.write_text((core.read_text(encoding="utf-8") if core.is_file() else "") + "# TASK-002 work\n", encoding="utf-8")

    errors = check_gate(builder.change_dir, "implemented")
    # 3.4 П9: the hiding of stale evidence is the order of the table - every task's Green first.
    assert "implemented.green (TASK-002)" in errors[0], errors
    stale = [i for i, e in enumerate(errors) if "implemented.current (TASK-001)" in e]
    assert stale and stale[0] > 0, errors


def test_check_gate_refuses_an_unknown_gate_as_advance_does(tmp_path: Path, repo_root: Path):
    """Codebase audit 2026-10-21: `check-gate --gate convreged` printed "passed" and exited 0."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-990", title="Typo").step_intake()
    errors = check_gate(builder.change_dir, "convreged")
    assert len(errors) == 1 and "unknown gate 'convreged'" in errors[0] and "converged" in errors[0]
    assert check_gate(builder.change_dir, "Intake") == []  # a known gate in any case still works


def test_a_v2_status_is_refused_by_the_schema_while_prose_may_say_targeting(tmp_path: Path, repo_root: Path):
    """The v2 vocabulary guard is the schemas' status enums; a dead text search was removed
    (codebase audit 2026-10-21), which, fixed, would have refused prose saying "targeting"."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-991", title="Legacy").step_intake().step_analyze()
    slice_file = next((builder.change_dir / "slices").glob("*.md"))
    text = slice_file.read_text(encoding="utf-8")
    slice_file.write_text(text + "\nThis slice is targeting the public API.\n", encoding="utf-8")
    assert not any("targeting" in e for e in validate_change_package(builder.change_dir))
    slice_file.write_text(text.replace("status: draft", "status: targeting"), encoding="utf-8")
    assert any("'targeting' is not one of" in e for e in validate_change_package(builder.change_dir))
