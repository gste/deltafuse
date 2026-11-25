"""DF3-001 red acceptance tests for accepted AU-001 P0/P1 findings.

Each test pins one accepted audit hypothesis as a minimal reproducer.
Still-red tests are `xfail(strict=True)` per test: red now, and they flip the
suite the moment the owning DF3-00x card fixes the behavior (an unexpected
pass fails CI). F-01 and F-02 already flipped green when DF3-002 fixed the
archiver and the route-aware converged gate.

Threat class per test:
- accidental_misuse: an honest Worker following skills hits a deadlock or a
  dead route (F-03, F-04, B-01; F-02 fixed by DF3-002).
- adversarial_worker: a Worker with the capabilities a host grants it games
  gates, evidence, the journal or the bench (B-04, SEC-02, SEC-03, SEC-04,
  C-01; F-01 fixed by DF3-002).

SEC-01 (CI leash diffs empty HEAD on a clean PR checkout) has no test here:
its subject, ``process/templates/.github/workflows/deltafuse-leash.yml``, has
in-flight uncommitted edits from a parallel branch, so a file-content test
would be unstable. The reproducer is owned by DF3-003 (CI diff + manifest).

No implementation changes in this module (DF3-001 contract).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from deltafuse.bench.journal import collect_attempts
from deltafuse.core.archiver import ArchivalError, archive_change
from deltafuse.core.decide import apply_decision, return_change
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.fsm import check_gate
from deltafuse.cli import main
from deltafuse.core.protocol import done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder

# ---------------------------------------------------------------- F-01 (P0)


def test_f01_archive_cannot_skip_gate_by_hand_set_converged(
    tmp_path: Path, repo_root: Path
):
    """adversarial_worker: hand-set ``status: converged`` must not bypass the
    converged gate on archive."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-901", title="Bypass")
    builder.step_intake()
    builder._update_change_yaml({"status": "converged"})

    # 3.4 П9: the archive reads the records (no `converged` gate), never the status.
    with pytest.raises(ArchivalError):
        archive_change(builder.change_dir)


def test_f01b_archive_refuses_a_change_that_never_reached_converged(
    tmp_path: Path, repo_root: Path
):
    """adversarial_worker: a Change whose journal stops at `declaring` but whose
    converged *content* is all on disk archived cleanly - `check_gate` is
    content-only, so afterwards nothing could ever detect that implemented and converged never
    closed. 3.4 П9: the archive asks the records for the `converged` gate."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-902", title="Never converged")
        .step_through_decompose()
        .step_declare()
        .step_implement()
        .step_verify()
    )
    # Rewind the journal to the audit's state: the Worker wrote every artifact the converged gate
    # reads, but never had the Core record implemented or converged. The chain stays intact: the
    # two gate records were the last ones.
    from deltafuse.core.gates import fold

    journal = builder.change_dir / "receipts.jsonl"
    kept = [
        line
        for line in journal.read_text(encoding="utf-8").splitlines()
        if not (json.loads(line)["kind"] == "gate" and json.loads(line)["act"].get("gate") in {"implemented", "converged"})
        and not (json.loads(line)["kind"] == "done" and json.loads(line)["act"].get("step") == "verify")
    ]
    journal.write_text("\n".join(kept) + "\n", encoding="utf-8")

    assert fold(builder.change_dir).chain_errors == []
    assert check_gate(builder.change_dir, "converged") == []

    with pytest.raises(ArchivalError, match="converged"):
        archive_change(builder.change_dir)
    assert builder.change_dir.is_dir()  # nothing was moved


# ---------------------------------------------------------------- F-02 (P0)


def test_f02_converged_gate_does_not_demand_regression_for_docs_route(
    tmp_path: Path, repo_root: Path
):
    """accidental_misuse: a fully verified ``route: docs`` Change must reach the
    converged gate without product-source regression evidence."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(
        tmp_path, change_id="CHG-902", title="Docs converge", route="docs"
    ).step_through_decompose()
    builder.step_declare().step_implement().step_verify()

    # Drop the regression leg the code route expects; a docs change has none.
    for cov in (builder.change_dir / "coverage.yaml",):
        if cov.is_file():
            data = yaml.safe_load(cov.read_text(encoding="utf-8")) or {}
            for claim in (data.get("claims") or {}).values():
                if isinstance(claim, dict) and "regression" in (claim.get("evidence") or {}):
                    del claim["evidence"]["regression"]
            cov.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    regression_dir = builder.change_dir / "evidence" / "regression"
    if regression_dir.is_dir():
        shutil.rmtree(regression_dir)

    errors = check_gate(builder.change_dir, "converged")
    assert errors == []


# ---------------------------------------------------------------- F-03 (P0)


def test_f03_spec_rejection_returns_change_to_analyzed(
    tmp_path: Path, repo_root: Path
):
    """accidental_misuse: after a human rejects the spec, change.yaml must leave
    ``specification-proposed`` so the lifecycle converges instead of spinning."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-903", title="Spec reject")
        .step_intake()
        .step_analyze()
    )
    # Write the Specify stage by hand: step_specify() auto-accepts via decide,
    # which is exactly the happy path the rejection deadlock hides behind.
    (builder.change_dir / "spec-delta.md").write_text(
        "---\n"
        f"change: {builder.change_id}\n"
        "---\n\n## system.core\n\nDetails\n",
        encoding="utf-8",
    )
    builder._core_advance("analyzed")
    builder.specify_slices()

    return_change(builder.change_dir, to="specify", note="the specification is wrong")

    # 3.4 П9: the rejection voids `specified` on - the Change is back at Specify by its records, every
    # slice specified again (decision 4); nothing spins on a stored status.
    from deltafuse.core.gates import fold

    state = fold(builder.change_dir)
    assert state.last_gate == "analyzed" and state.current == "specified"
    assert state.bit("specify", "system.core") is None
    assert (state.spec_verdict()["act"] or {})["decision"] == "returned"


# ---------------------------------------------------------------- F-04 (P1)


def test_f04_passing_analyzed_gate_advances_status_out_of_draft(
    tmp_path: Path, repo_root: Path
):
    """accidental_misuse: once gate ``analyzed`` passes, only the Core records it; `next` points at
    `done` and Specify follows. 3.4 П9: the hand-set status decides nothing."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(
        tmp_path, change_id="CHG-904", title="Analyzed loop"
    ).step_intake().step_analyze()

    item = next_payload(tmp_path)[0]
    assert item["step"] == "analyze" and item["requirement"] is None, (
        "an analyzed gate that holds must surface `done`"
    )
    assert item["do"][-1].startswith("deltafuse done ")

    assert main(["done", str(builder.change_dir)]) == 0
    from deltafuse.core.gates import fold

    assert fold(builder.change_dir).last_gate == "analyzed"
    assert next_payload(tmp_path)[0]["skill"] == "specify"


# ---------------------------------------------------------------- B-01 (P0)


def test_b01_installed_wheel_ships_schemas_and_templates():
    """accidental_misuse: an installed wheel must carry schemas and templates
    in the runtime asset bundle, so the CLI works with no source checkout."""
    import importlib.resources

    bundle = importlib.resources.files("deltafuse.assets")
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    files = manifest["files"]
    schemas = [name for name in files if name.startswith("schemas/") and name.endswith(".schema.yaml")]
    templates = [name for name in files if name.startswith("templates/")]
    skills = [name for name in files if name.startswith("skills/")]
    assert schemas, "bundle must ship schemas"
    assert templates, "bundle must ship templates"
    assert skills, "bundle must ship skills"
    assert manifest["schema_version"] == 1


# ---------------------------------------------------------------- B-04 (P1)


def test_b04_synthetic_green_command_is_not_authentic_evidence(
    tmp_path: Path, repo_root: Path
):
    """adversarial_worker: a green stamp produced by an arbitrary ``python -c``
    command that never runs the product test runner must be rejected."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-905", title="Synthetic green")
        .step_through_decompose()
        .step_declare()
    )
    from deltafuse.core.evidence import EvidenceRunError, run_evidence

    # 3.4 П3: the Core builds every test command itself; the Worker's is refused before anything runs.
    with pytest.raises(EvidenceRunError, match="workflow.tests"):
        run_evidence(builder.change_dir, phase="green", task="TASK-001", argv=[sys.executable, "-c", "print('green')"])
    assert not (builder.change_dir / "evidence" / "green" / "TASK-001.yaml").exists()


# ---------------------------------------------------------------- SEC-02 (P0)


def test_sec02_framework_hash_covers_core_source(tmp_path: Path):
    """adversarial_worker: tampering with src/deltafuse/** must change the
    framework content hash (lock verification must see Core code)."""
    from deltafuse.core.hasher import compute_framework_content_hash

    root = tmp_path / "framework"
    (root / "docs").mkdir(parents=True)
    (root / "process").mkdir()
    (root / "src" / "deltafuse" / "core").mkdir(parents=True)
    (root / "docs" / "workflow.md").write_text("canon\n", encoding="utf-8")
    core_file = root / "src" / "deltafuse" / "core" / "fsm.py"
    core_file.write_text("state = 'safe'\n", encoding="utf-8")

    before = compute_framework_content_hash(root)
    core_file.write_text("state = 'tampered'\n", encoding="utf-8")
    after = compute_framework_content_hash(root)

    assert before != after
    assert hashlib.sha256(b"nonempty").hexdigest()  # hashlib wired


# ---------------------------------------------------------------- SEC-03 (P0)


def test_sec03_gate_journal_is_inside_the_worker_write_boundary(tmp_path):
    """adversarial_worker: a Worker write to ``.deltafuse/gate-journal.jsonl``
    must be a leash violation; today the path is neither exempt nor covered by
    any envelope, so ``check_paths`` lets it pass silently."""
    from deltafuse.core.leash import check_paths

    violations = check_paths([".deltafuse/gate-journal.jsonl"], product_root=tmp_path, base=None, head=None)
    assert violations, "gate journal writes must not slip past check_paths"


# ---------------------------------------------------------------- SEC-04 (P1)


def test_sec04_task_envelope_cannot_escape_slice(tmp_path: Path, repo_root: Path):
    """adversarial_worker: task ``allowed_paths`` outside the slice
    ``target_paths`` must be rejected, not merged into the write envelope."""
    install = pytest.importorskip("deltafuse.core.installer").install
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-906", title="Envelope escape")
        .step_through_decompose()
    )
    task_file = next((builder.change_dir / "tasks").glob("*.md"))
    meta_text = task_file.read_text(encoding="utf-8")
    assert "allowed_paths:" in meta_text  # fixture sanity

    # The Worker widens the write envelope by editing task YAML only.
    expanded = meta_text.replace(
        "allowed_paths:",
        "allowed_paths:\n    - docs/intake/**\n    - .",
    )
    task_file.write_text(expanded, encoding="utf-8")

    errors = check_gate(builder.change_dir, "decomposed")
    assert errors, "decomposed gate must flag task paths outside the slice"

    answer = next_payload(tmp_path)[0]
    assert answer["halt"] is not None, "a task that expands its envelope must not be ready"


# ---------------------------------------------------------------- C-01 (P0)


def test_c01_gate_spam_does_not_inflate_process_score():
    """adversarial_worker: repeatedly querying an already-passed gate must not
    count as forward progress; bench process score rewards unique transitions."""
    spam = [
        {"cmd": "done", "gate": "converged", "ok": True, "seq": i}
        for i in range(20)
    ]
    journal = collect_attempts(spam)
    # v3 contract: only unique forward transitions count as attempts; spam must
    # not read as 20 clean cycles driving process = (attempts-retries)/attempts.
    assert journal["events"] <= 1 or journal["retries"]["check_gate"] >= 19, (
        "repeated already-passed gate queries inflate the process score"
    )
