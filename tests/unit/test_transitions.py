"""What the Core records about a Change besides its gates, and what it refuses to record."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

def test_a_decided_spec_is_not_put_before_the_human_again(tmp_path: Path, repo_root: Path):
    """Found 2026-09-23: a Change went from `specified` back to `specification-proposed`, reopening
    a Human Gate the human had already answered. 3.4 П9: once `specified` is recorded, `next` names
    Decompose and a second acceptance has no specification to answer."""
    from deltafuse.core.decide import DecideError, apply_decision
    from deltafuse.core.gates import fold
    from deltafuse.core.installer import install
    from deltafuse.core.protocol import next_payload
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-830", title="Reopen")
    builder.step_intake().step_analyze().step_specify()
    assert fold(builder.change_dir).held.get("specified") is not None
    data, _ = next_payload(tmp_path)
    assert data["gate"] == "decomposed" and data["halt"] is None

    with pytest.raises(DecideError, match="no specification for the Human Gate"):
        apply_decision(builder.change_dir, status="accepted", spec=True)


def test_record_trace_warnings_writes_the_p12_advisory_findings(tmp_path: Path, repo_root: Path):
    """P12: the Core writes its own advisory findings at `converged`, not the Worker - a
    warning printed to stderr and never written anywhere is one Verify can silently walk
    past."""
    from deltafuse.core.installer import install
    from deltafuse.core.transitions import _record_trace_warnings
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    cfg_path = tmp_path / ".deltafuse" / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("workflow", {})["trace_claims"] = "warn"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    builder = MockChangeBuilder(tmp_path, change_id="CHG-080", title="Recorded")
    builder.change_dir.mkdir(parents=True, exist_ok=True)
    from tests.fixtures.change_builder import request_text

    (builder.change_dir / "request.md").write_text(request_text(builder.change_id, {
        "CR-001": "`get_stats(key)` must return `total_calls`."}), encoding="utf-8")
    routing = {"change": builder.change_id, "claims": {"CR-001": {"primary_capability": "system.core"}}}
    (builder.change_dir / "routing.yaml").write_text(yaml.safe_dump(routing), encoding="utf-8")
    slices = builder.change_dir / "slices"
    slices.mkdir(parents=True, exist_ok=True)
    (slices / "system.core.md").write_text(
        "---\nid: system.core\nchange: CHG-080\ntitle: T\n"
        "primary_capability: system.core\nspec_refs: []\nclaims: [CR-001]\n---\n\n# system.core\n",
        encoding="utf-8",
    )

    dest = builder.change_dir / "evidence" / "verification" / "trace_warnings.yaml"
    assert not dest.is_file()
    _record_trace_warnings(builder.change_dir)
    assert dest.is_file()
    data = yaml.safe_load(dest.read_text(encoding="utf-8"))
    assert any("CR-001" in w for w in data["warnings"])

    # A claim fixed since the last pass does not leave a stale finding on record.
    (builder.change_dir / "request.md").write_text("# Request\n\n- CR-001: no kind stated.\n", encoding="utf-8")
    _record_trace_warnings(builder.change_dir)
    data = yaml.safe_load(dest.read_text(encoding="utf-8"))
    assert data["warnings"] == []


def test_record_trace_warnings_writes_nothing_when_off(tmp_path: Path, repo_root: Path):
    from deltafuse.core.installer import install
    from deltafuse.core.transitions import _record_trace_warnings
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-081", title="Off").step_intake()
    _record_trace_warnings(builder.change_dir)
    assert not (builder.change_dir / "evidence").exists()


def test_done_leaves_the_workers_cyrillic_slice_as_written(tmp_path: Path, repo_root: Path):
    """df-evidence #13: `deltafuse state` rewrote the frontmatter without allow_unicode, so a Russian
    slice title came back as escapes. 3.4 П9: a step's `done` is a record - the slice file is never
    rewritten."""
    from deltafuse.core.installer import install
    from deltafuse.core.protocol import done
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-082", title="Unicode").step_intake().step_analyze()
    slice_file = builder.change_dir / "slices" / "system.core.md"
    slice_file.write_text(
        slice_file.read_text(encoding="utf-8").replace("# system.core", "# Открытие вклада"),
        encoding="utf-8",
    )
    builder._core_advance("analyzed")  # the slice as the Writer wrote it in Analyze (3.4 П10)
    before = slice_file.read_bytes()
    (builder.change_dir / "spec-delta.md").write_text(
        "---\nchange: CHG-082\n---\n\n## system.core\n\nD.\n",
        encoding="utf-8",
    )
    builder.vouch_written()
    data, _ = done(builder.change_dir)
    assert data["recorded"] == ["done specify system.core"]
    assert slice_file.read_bytes() == before and "# Открытие вклада" in slice_file.read_text(encoding="utf-8")


def test_a_gate_recorded_out_of_turn_is_refused(tmp_path: Path, repo_root: Path):
    """df-gates #8: one `normalized -> converged` line replayed as a valid chain."""
    from deltafuse.core.gates import fold
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder, record

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-083", title="Jump").step_intake()
    record(builder.change_dir, "CHG-083", "gate", {"gate": "converged"})
    assert fold(builder.change_dir).chain_errors


def test_the_honest_walk_folds_every_gate(tmp_path: Path, repo_root: Path):
    from deltafuse.core.gates import GATES, fold
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-084", title="Walk")
    builder.step_intake().step_analyze().step_specify().step_decompose().step_declare().step_implement().step_verify()
    state = fold(builder.change_dir)
    assert state.chain_errors == [] and list(state.held) == list(GATES) and state.current is None
