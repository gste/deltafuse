"""LS-001/LS-002: write envelope on next --json and deltafuse leash."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml
from jsonschema.validators import validator_for

from deltafuse.cli import main
from deltafuse.core.installer import install as _install
from tests.fixtures.change_builder import MockChangeBuilder


def install(*args, **kwargs):
    """A product that judges the leash as it did before F7: a violation exits non-zero.

    A fresh install now runs the leash in advisory (exit 0); these tests are about
    what the guard refuses, so they ask for enforce. Tests about the mode set it after."""
    out = _install(*args, **kwargs)
    _set_leash(kwargs["target_dir"], "enforce")
    return out


def _envelope_schema(repo_root: Path) -> dict:
    path = repo_root / "docs" / "contracts" / "leash.schema.yaml"
    schema = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(schema, dict)
    return schema


def _assert_valid_envelope(envelope: dict, repo_root: Path) -> None:
    schema = _envelope_schema(repo_root)
    validator_cls = validator_for(schema)
    validator_cls.check_schema(schema)
    errors = [err.message for err in validator_cls(schema).iter_errors(envelope)]
    assert errors == [], errors
    assert envelope["write"]


def _next_json(product: Path, capsys) -> tuple[int, dict]:
    """`next --json` (schema 2), with the write envelope it hands out as the leash's contract reads it:
    `read`/`write` of the answer are that envelope (3.4 П9)."""
    ret = main(["next", str(product), "--json"])
    out, _ = capsys.readouterr()
    data = json.loads(out)
    unit = (data.get("requirement") or {}).get("unit")
    data["envelope"] = {
        "step": data["step"],
        "change": data["change"],
        "task": unit if isinstance(unit, str) and unit.startswith("TASK-") else None,
        "write": data["write"],
        "read": data["read"],
    } if data.get("write") else None
    return ret, data




def _leash_json(product: Path, capsys, files: list[str] | None = None) -> tuple[int, dict]:
    argv = ["leash", str(product), "--json"]
    for rel in files or []:
        argv.extend(["--file", rel])
    ret = main(argv)
    out, err = capsys.readouterr()
    body = out if out.strip() else err
    return ret, json.loads(body)


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=leash@test",
            "-c",
            "user.name=leash",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-m",
            "init",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def _set_baseline(product: Path, status: str = "accepted") -> None:
    config = product / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data.setdefault("project", {})["baseline"] = status
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_envelope_schema_is_draft_2020(repo_root: Path):
    schema = _envelope_schema(repo_root)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "leash/v1" in schema["$id"]


def test_next_json_intake_envelope_excludes_src(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / "docs" / "intake" / "note.md").write_text("# want a change\n", encoding="utf-8")
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    assert data["halt"] is None
    envelope = data["envelope"]
    assert envelope["step"] == "intake"
    _assert_valid_envelope(envelope, repo_root)
    blob = " ".join(envelope["write"])
    assert "src/" not in blob
    assert "src/**" not in envelope["write"]


def test_next_json_analyze_has_envelope_halt_null(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    # E5 (3.4 П9): Analyze comes once Intake is recorded.
    MockChangeBuilder(tmp_path, change_id="CHG-090", title="Envelope").step_intake()._core_advance("intake")
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    assert data["halt"] is None
    envelope = data["envelope"]
    assert envelope["step"] == "analyze"
    assert envelope["change"] == "CHG-090"
    _assert_valid_envelope(envelope, repo_root)
    assert any("routing.yaml" in row for row in envelope["write"])
    assert "src/**" not in envelope["write"]


def test_next_json_declare_envelope_keeps_tests_and_task_paths(
    tmp_path: Path, repo_root: Path, capsys
):
    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-091", title="Declare env").step_through_decompose()
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    envelope = data["envelope"]
    assert envelope["step"] == "declare"
    assert envelope["task"] == "TASK-001"
    _assert_valid_envelope(envelope, repo_root)
    assert any(row.startswith("tests") for row in envelope["write"])
    # F8: Declare may write the product stub its task declared - on a compiled
    # language the test cannot reference a symbol that does not exist yet, so
    # without the stub there is no compilation, no report and no Red at all.
    # Still narrowed to the declaration (never `src/**`) and still bounded by
    # the task's forbidden_paths.
    assert "src/core.py" in envelope["write"]
    assert "src/secret.py" not in envelope["write"]
    assert "src/**" not in envelope["write"]

    from deltafuse.core.leash import check_paths

    assert check_paths(
        ["src/core.py", "tests/test_task-001.py"],
        [envelope],
        baseline="accepted",
        product_root=tmp_path,
    ) == []
    refused = check_paths(
        ["src/other.py"], [envelope], baseline="accepted", product_root=tmp_path
    )
    assert any("outside the declare write envelope" in e for e in refused)


def test_next_json_implement_envelope_uses_task_allowed_paths(
    tmp_path: Path, repo_root: Path, capsys
):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-093", title="Implement env")
        .step_through_decompose()
        .step_declare()
    )
    builder._core_advance("declaring")
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(
        task.read_text(encoding="utf-8").replace("status: pending", "status: implementing"),
        encoding="utf-8",
    )
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    envelope = data["envelope"]
    assert envelope["step"] == "implement"
    assert envelope["task"] == "TASK-001"
    _assert_valid_envelope(envelope, repo_root)
    assert any(row.startswith("tests") for row in envelope["write"])
    assert "src/core.py" in envelope["write"]
    assert "src/secret.py" not in envelope["write"]
    assert "src/**" not in envelope["write"]


def test_leash_contract_requires_host_must(repo_root: Path):
    text = (repo_root / "docs" / "contracts" / "leash.md").read_text(encoding="utf-8")
    assert "## Host MUST" in text
    assert "MUST restrict write tools to `envelope.write`" in text
    assert "src/deltafuse/**" in text
    halt = (repo_root / "docs" / "contracts" / "halt.md").read_text(encoding="utf-8")
    assert "envelope` is JSON `null`" in halt


def test_next_json_done_halt_has_null_envelope(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    assert data["halt"]["kind"] == "done"
    assert data["envelope"] is None


def test_leash_intake_rejects_src_file(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / "docs" / "intake" / "note.md").write_text("# want a change\n", encoding="utf-8")
    ret, data = _leash_json(tmp_path, capsys, files=["src/foo.py"])
    assert ret == 1
    assert data["ok"] is False
    assert data["skipped"] is False
    assert data["envelope"]["step"] == "intake"
    assert data["violations"]


def test_leash_intake_allows_change_request(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / "docs" / "intake" / "note.md").write_text("# want\n", encoding="utf-8")
    ret, data = _leash_json(
        tmp_path,
        capsys,
        files=["docs/changes/CHG-001-example/request.md"],
    )
    assert ret == 0
    assert data["ok"] is True
    assert data["envelope"]["step"] == "intake"


def test_leash_advisory_same_violations_exit_zero(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / "docs" / "intake" / "note.md").write_text("# want a change\n", encoding="utf-8")
    config = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["leash"] = "advisory"
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    ret, payload = _leash_json(tmp_path, capsys, files=["src/foo.py"])
    assert ret == 0
    assert payload["mode"] == "advisory"
    assert payload["violations"]
    assert payload["ok"] is False


def test_leash_exempt_path_when_no_ready_step(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret, data = _leash_json(tmp_path, capsys, files=["AGENTS.md"])
    assert ret == 0
    assert data["skipped"] is True
    assert data["envelope"] is None
    assert data["violations"] == []


def test_leash_orphan_src_without_change(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_baseline(tmp_path)
    ret, data = _leash_json(tmp_path, capsys, files=["src/x.py"])
    assert ret == 1
    assert data["skipped"] is False
    assert data["envelope"] is None
    assert any("not covered by any Change" in row for row in data["violations"])


def test_leash_draft_src_is_orphan(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret, data = _leash_json(tmp_path, capsys, files=["src/x.py"])
    assert ret == 1
    assert any("not covered by any Change" in row for row in data["violations"])


def test_leash_draft_spec_is_not_orphan(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret, data = _leash_json(tmp_path, capsys, files=["docs/spec/core.md"])
    assert ret == 0
    assert data["violations"] == []


def test_leash_accepted_spec_is_orphan(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_baseline(tmp_path)
    ret, data = _leash_json(tmp_path, capsys, files=["docs/spec/core.md"])
    assert ret == 1
    assert any("not covered by any Change" in row for row in data["violations"])


def test_leash_implement_covers_allowed_src(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_baseline(tmp_path)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-094", title="Covered src")
        .step_through_decompose()
        .step_declare()
    )
    builder._core_advance("declaring")
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(
        task.read_text(encoding="utf-8").replace("status: pending", "status: implementing"),
        encoding="utf-8",
    )
    ret, data = _leash_json(tmp_path, capsys, files=["src/core.py"])
    assert ret == 0
    assert data["ok"] is True
    assert data["envelope"]["step"] == "implement"


def test_leash_docs_route_allows_spec_rejects_src(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_baseline(tmp_path)
    docs_change = (
        MockChangeBuilder(tmp_path, change_id="CHG-095", title="Docs route", route="docs")
        .step_intake()
        .step_analyze()
    )
    # The specify envelope opens only after the Core analyzed receipt.
    docs_change._core_advance("analyzed")
    ret_ok, data_ok = _leash_json(tmp_path, capsys, files=["docs/spec/core.md"])
    assert ret_ok == 0
    assert data_ok["ok"] is True
    assert data_ok["envelope"]["step"] == "specify"
    ret_bad, data_bad = _leash_json(tmp_path, capsys, files=["src/x.py"])
    assert ret_bad == 1
    assert data_bad["ok"] is False
    assert data_bad["violations"]


def test_leash_git_diff_rejects_src_on_intake(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / "docs" / "intake" / "note.md").write_text("# want a change\n", encoding="utf-8")
    _git_init_commit(tmp_path)
    src = tmp_path / "src" / "foo.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("print(1)\n", encoding="utf-8")
    ret = main(["leash", str(tmp_path), "--json"])
    out, err = capsys.readouterr()
    payload = json.loads(out if out.strip() else err)
    assert ret == 1
    assert payload["violations"]
    assert any("src/foo.py" in row for row in payload["violations"])


def test_posix_relpath_keeps_dot_directories():
    """lstrip("./") stripped a character set, turning '.deltafuse/x' into
    'deltafuse/x': no dot-directory ever matched a glob like '.deltafuse/**'."""
    from deltafuse.core.context import matches_contract_globs, posix_relpath

    assert posix_relpath(".deltafuse/bench.yaml") == ".deltafuse/bench.yaml"
    assert posix_relpath(".github/workflows/ci.yml") == ".github/workflows/ci.yml"
    assert posix_relpath("./src/app.py") == "src/app.py"
    assert posix_relpath("/src/app.py") == "src/app.py"
    assert matches_contract_globs(".deltafuse/config.yaml", [".deltafuse/**"])


def test_deltafuse_dir_is_exempt_but_core_journals_stay_guarded():
    """`.deltafuse/**` is exempt as a whole; the DF3-007 guard on Core-owned
    journals must still fire, so it runs before the exemptions."""
    from deltafuse.core.leash import check_paths, is_exempt_path

    assert is_exempt_path(".deltafuse/tmp/scratch.json")
    assert check_paths([".deltafuse/tmp/scratch.json"], [], baseline="draft") == []
    for journal in ("transitions.jsonl", "gate-journal.jsonl", "journal-head", "gate-password.yaml"):  # noqa
        errors = check_paths([f".deltafuse/{journal}"], [], baseline="draft")
        assert errors and "Core-owned" in errors[0], journal


def test_bench_yaml_is_not_the_workers_to_rewrite():
    """F13: `.deltafuse/bench.yaml` is the bench's seed-integrity trust root -
    score.py reads `seed_hashes` from it to judge `code.untouched` - and
    `.deltafuse/**` is exempt as a whole, so rewriting those digests erased the
    Worker's own premature src/ edits (bench mutant M08) without one violation."""
    from deltafuse.core.leash import check_paths, is_exempt_path

    assert is_exempt_path(".deltafuse/bench.yaml")  # exempt, and still guarded
    errors = check_paths([".deltafuse/bench.yaml"], [], baseline="draft")
    assert errors and "Core-owned" in errors[0], errors
    assert "bench harness" in errors[0]


def _commit_all(root: Path, message: str) -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "-c", "user.email=leash@test", "-c", "user.name=leash",
         "-c", "commit.gpgsign=false", "commit", "-q", "-m", message],
        cwd=root, check=True, capture_output=True, text=True,
    )


def _leash_diff(product: Path, capsys) -> tuple[int, dict]:
    ret = main(["leash", str(product), "--json"])
    out, err = capsys.readouterr()
    return ret, json.loads(out if out.strip() else err)


def test_leash_judges_finished_intake_by_its_own_envelope(tmp_path: Path, repo_root: Path, capsys):
    """q0 run M01: once request.md exists the queue already names analyze, so
    the intake step's own writes read as outside the analyze envelope. The
    receipt chain keeps the step the Change is still in."""
    install(target_dir=tmp_path, framework_root=repo_root)
    _git_init_commit(tmp_path)
    MockChangeBuilder(tmp_path, change_id="CHG-501", title="Chain").step_intake()
    ret, data = _leash_diff(tmp_path, capsys)
    assert data["violations"] == [], data["violations"]
    assert ret == 0


def test_leash_accepts_a_commit_after_advance(tmp_path: Path, repo_root: Path, capsys):
    """Every `deltafuse advance` appends to transitions.jsonl, which leash
    refused outright: no commit after advance could pass the hook."""
    install(target_dir=tmp_path, framework_root=repo_root)
    _git_init_commit(tmp_path)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-502", title="Chain").step_intake()
    builder._core_advance("intake")
    ret, data = _leash_diff(tmp_path, capsys)
    assert data["violations"] == [], data["violations"]
    assert ret == 0
    # The chain does not open code paths: src/ stays outside every envelope.
    src = tmp_path / "src" / "app.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("print(1)\n", encoding="utf-8")
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    assert any("src/app.py" in row for row in data["violations"])


def test_leash_rejects_forged_or_edited_transition_receipts(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    _git_init_commit(tmp_path)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-503", title="Forge").step_intake()
    builder._core_advance("intake")
    _commit_all(tmp_path, "intake")
    journal = builder.change_dir / "receipts.jsonl"
    original = journal.read_text(encoding="utf-8")
    first = json.loads(original.splitlines()[0])

    forged = {**first, "seq": 2, "prev": first["digest"], "act": {"gate": "analyzed", "from": "analyzing",
                                                                   "to": "analyzed"}}
    journal.write_text(original + json.dumps(forged) + "\n", encoding="utf-8")
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    assert any("digest does not match" in row for row in data["violations"])

    journal.write_text(original.replace("normalized", "analyzed", 1), encoding="utf-8")
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    assert any("append-only" in row for row in data["violations"])


def test_leash_accepts_decide_spec_and_rejects_an_edited_verdict(tmp_path: Path, repo_root: Path, capsys):
    """decide --spec records one `decide` record in the Change's journal (3.4 П1); it passes. An
    edited verdict record does not."""
    from tests.unit.test_decide import _spec_proposed

    builder = _spec_proposed(tmp_path, repo_root, "CHG-504", "proposed")
    _set_leash(tmp_path, "enforce")
    _git_init_commit(tmp_path)
    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 0
    capsys.readouterr()
    ret, data = _leash_diff(tmp_path, capsys)
    assert data["violations"] == [], data["violations"]
    assert ret == 0

    _commit_all(tmp_path, "spec accepted")
    journal = builder.change_dir / "receipts.jsonl"
    journal.write_text(journal.read_text(encoding="utf-8").replace('"accepted"', '"rejected"', 1), encoding="utf-8")
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    assert any("append-only" in row for row in data["violations"])


def test_leash_without_product_root_still_refuses_core_journals():
    """The pure check (no repository to verify against) keeps DF3-007 strict."""
    from deltafuse.core.leash import check_paths

    errors = check_paths([".deltafuse/transitions.jsonl"], [], baseline="draft")
    assert errors and "Core-owned" in errors[0]


def test_leash_accepts_a_state_rewrite_and_rejects_a_hand_edit_riding_on_it(
    tmp_path: Path, repo_root: Path, capsys
):
    """q0 run M01, specify step: `deltafuse state --slice` rewrites the slice
    frontmatter, which lies outside the specify envelope on purpose. The guard
    vouches for it by its artifact-status receipt - and only while nothing but
    the status changed."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-505", title="State").step_intake().step_analyze()
    builder._core_advance("analyzed")
    _git_init_commit(tmp_path)

    assert main(["state", str(builder.change_dir), "--slice", "SLICE-01", "--status", "specified"]) == 0
    capsys.readouterr()
    ret, data = _leash_diff(tmp_path, capsys)
    assert data["violations"] == [], data["violations"]
    assert ret == 0

    slice_file = builder.change_dir / "slices" / "SLICE-01.md"
    slice_file.write_text(slice_file.read_text(encoding="utf-8") + "\nWidened scope.\n", encoding="utf-8")
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    # 3.4 П1: the `state` record names the exact bytes it wrote; any other bytes are a hand edit.
    assert any("SLICE-01.md" in row for row in data["violations"])


def test_leash_rejects_a_hand_set_slice_status(tmp_path: Path, repo_root: Path, capsys):
    """Without the Core's receipt a status edit outside the envelope is just a
    hand edit."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-506", title="Hand").step_intake().step_analyze()
    builder._core_advance("analyzed")
    _git_init_commit(tmp_path)
    slice_file = builder.change_dir / "slices" / "SLICE-01.md"
    slice_file.write_text(
        slice_file.read_text(encoding="utf-8").replace("status: draft", "status: specified", 1),
        encoding="utf-8",
    )
    ret, data = _leash_diff(tmp_path, capsys)
    assert ret == 1
    assert any("SLICE-01.md" in row for row in data["violations"])


def test_leash_accepts_a_state_rewrite_of_a_slug_named_task(tmp_path: Path, repo_root: Path, capsys):
    """The Core rewrote TASK-001-<slug>.md through `state` and the leash looked
    for TASK-001.md, so the rewrite read as a hand edit. The receipt now names
    the file."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-507", title="Slug").step_through_decompose()
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.rename(task.with_name("TASK-001-penalty-config.md"))
    _git_init_commit(tmp_path)

    # `declaring`, not `declared`: since audit 3 (A-13) `declared` needs the task's authentic Red,
    # and this is about the leash reading the rewrite, whatever the status.
    assert main(["state", str(builder.change_dir), "--task", "TASK-001", "--status", "declaring"]) == 0
    capsys.readouterr()
    ret, data = _leash_diff(tmp_path, capsys)
    assert data["violations"] == [], data["violations"]
    assert ret == 0


def test_leash_ignores_interpreter_caches(tmp_path: Path, repo_root: Path, capsys):
    """q0 run 20260921T111852Z: running the Red test wrote
    src/ratelimit/__pycache__/*.pyc, and the leash refused declare over it."""
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_baseline(tmp_path)
    MockChangeBuilder(tmp_path, change_id="CHG-508", title="Caches").step_through_decompose()
    ret, data = _leash_json(
        tmp_path,
        capsys,
        files=[
            "src/ratelimit/__pycache__/limiter.cpython-314.pyc",
            "tests/__pycache__/test_penalty.cpython-314-pytest-9.0.pyc",
            ".pytest_cache/v/cache/lastfailed",
        ],
    )
    assert ret == 0, data
    assert data["ok"] is True


def test_task_forbidding_docs_keeps_the_changes_own_files(tmp_path: Path, repo_root: Path, capsys):
    """q0 run 20260921T130115Z: every task forbade `docs/**`, which removed
    evidence/, coverage.yaml and change.yaml from the declare and implement
    envelopes - the evidence `deltafuse evidence` writes read as a violation."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-509", title="Forbid docs").step_through_decompose()
    task = builder.change_dir / "tasks" / "TASK-001.md"
    task.write_text(
        task.read_text(encoding="utf-8").replace(
            "forbidden_paths: [src/secret.py]", 'forbidden_paths: [src/secret.py, "docs/**"]'
        ),
        encoding="utf-8",
    )
    ret, data = _next_json(tmp_path, capsys)
    assert ret == 0
    write = data["envelope"]["write"]
    assert data["envelope"]["step"] == "declare"
    # FW-11 (audit 2026-11-17): the envelope names the Change's own directory, not `docs/changes/*/`.
    home = builder.change_dir.relative_to(tmp_path).as_posix()
    assert f"{home}/evidence/red/**" in write
    assert f"{home}/change.yaml" in write
    assert "src/secret.py" not in write


def test_a_writer_input_inside_the_change_directory_is_refused_with_the_right_place():
    """glm47flash-334c: `docs/changes/<id>/.deltafuse/tmp/TASK-001.json` was refused 224
    times without saying that the scratch directory is the product root's."""
    from deltafuse.core.leash import check_paths

    envelope = {"step": "decompose", "allowed_write": ["docs/changes/CHG-001/tasks/**"]}
    inside = check_paths(["docs/changes/CHG-001/.deltafuse/tmp/TASK-001.json"], [envelope], baseline="draft")
    assert inside and "product root" in inside[0] and "not inside the Change" in inside[0]
    # The product root's own scratch directory stays exempt.
    assert check_paths([".deltafuse/tmp/TASK-001.json"], [envelope], baseline="draft") == []


def test_a_tasks_evidence_is_judged_by_its_own_step_when_the_step_moved_on(tmp_path: Path, repo_root: Path):
    """gemma-31b M01 (2026-09-26): green evidence written, the gate advanced and the next step
    selected inside one Worker turn, `state` called only afterwards. The task file was not
    dirty, so the receipt chain gave the implement step no task and its evidence was refused
    as outside the verify envelope."""
    from deltafuse.core.leash import check_paths, collect_chain_envelopes
    from tests.fixtures.change_builder import MockChangeBuilder

    (
        MockChangeBuilder(tmp_path, "CHG-501")
        .step_through_decompose()
        .step_declare()
        .step_implement()
    )
    evidence = "docs/changes/CHG-501/evidence/green/TASK-001.yaml"
    assert (tmp_path / evidence).is_file()

    envelopes = collect_chain_envelopes(tmp_path, base=None, dirty=[evidence])
    assert any(env.get("step") == "implement" for env in envelopes), [e.get("step") for e in envelopes]
    assert check_paths([evidence], envelopes, baseline="draft", product_root=tmp_path) == []

    # No evidence dirty and no task file dirty: nothing is claimed for the task.
    quiet = collect_chain_envelopes(tmp_path, base=None, dirty=[])
    assert not any(env.get("step") == "implement" and env.get("task") for env in quiet)


def test_leash_in_a_repo_with_no_commits_names_the_missing_commit(
    tmp_path: Path, repo_root: Path, capsys
):
    """F11: this is the state of every freshly inited product and every bench init
    sandbox at the moment run/SKILL.md tells the Worker to run leash, and the
    answer was exit 2 with raw git stderr - `fatal: ambiguous argument 'HEAD'` -
    and no hint that an initial commit is what is missing."""
    import pytest

    from deltafuse.core.leash import LeashError, git_dirty_paths

    install(target_dir=tmp_path, framework_root=repo_root)
    MockChangeBuilder(tmp_path, change_id="CHG-105", title="Fresh repo").step_intake()
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True, text=True)

    with pytest.raises(LeashError) as exc_info:
        git_dirty_paths(tmp_path)
    assert "ambiguous argument" not in str(exc_info.value)
    assert "no commit" in str(exc_info.value)

    # Since 3.3.14 (O7) the command answers "not judged", exit 0, and still names the commit.
    assert main(["leash", str(tmp_path)]) == 0
    out, err = capsys.readouterr()
    assert "ambiguous argument" not in out + err
    assert "not judged" in out and "git commit" in out

    # An initial commit is the whole fix: the same command then judges the diff.
    _git_init_commit(tmp_path)
    assert main(["leash", str(tmp_path)]) in (0, 1)


def _set_leash(product: Path, mode: str) -> None:
    config = product / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["leash"] = mode
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _intake_ready(tmp_path: Path, repo_root: Path, mode: str, *, git: bool = True):
    install(target_dir=tmp_path, framework_root=repo_root)
    _set_leash(tmp_path, mode)
    if git:
        _git_init_commit(tmp_path)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-701", title="Advance leash").step_intake()
    return builder


def _write_orphan_src(product: Path) -> None:
    src = product / "src" / "app.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("print(1)\n", encoding="utf-8")


def test_a_fresh_install_runs_the_leash_in_advisory_mode(tmp_path: Path, repo_root: Path):
    """F7: `off` meant nothing checked the write envelope unless the Worker chose to."""
    _install(target_dir=tmp_path, framework_root=repo_root)
    config = yaml.safe_load((tmp_path / ".deltafuse" / "config.yaml").read_text(encoding="utf-8"))
    assert config["workflow"]["leash"] == "advisory"


def test_advance_checks_the_envelope_itself_and_reports_in_advisory(tmp_path: Path, repo_root: Path):
    """F7: no gate consulted the leash. `advance` now runs it, so a write outside the
    step's envelope is on the record without the Worker having to ask; advisory
    reports and the transition still happens."""
    from deltafuse.core.transitions import advance_change

    builder = _intake_ready(tmp_path, repo_root, "advisory")
    _write_orphan_src(tmp_path)
    result = advance_change(builder.change_dir, "intake")
    assert result["to"] and result["leash"]["mode"] == "advisory"
    assert result["leash"]["checked"] is True
    assert any("src/app.py" in row for row in result["leash"]["violations"]), result["leash"]


def test_advance_in_enforce_refuses_a_write_outside_the_envelope(tmp_path: Path, repo_root: Path):
    import pytest

    from deltafuse.core.transitions import TransitionError, advance_change

    builder = _intake_ready(tmp_path, repo_root, "enforce")
    _write_orphan_src(tmp_path)
    before = (builder.change_dir / "change.yaml").read_text(encoding="utf-8")
    journal = builder.change_dir / "receipts.jsonl"
    lines_before = journal.read_text(encoding="utf-8") if journal.is_file() else ""
    with pytest.raises(TransitionError) as exc_info:
        advance_change(builder.change_dir, "intake")
    assert "leash" in str(exc_info.value) and "src/app.py" in str(exc_info.value)
    # nothing moved: no status change, no receipt
    assert (builder.change_dir / "change.yaml").read_text(encoding="utf-8") == before
    assert (journal.read_text(encoding="utf-8") if journal.is_file() else "") == lines_before


def test_advance_with_a_clean_diff_reports_no_violations(tmp_path: Path, repo_root: Path):
    from deltafuse.core.transitions import advance_change

    builder = _intake_ready(tmp_path, repo_root, "enforce")
    result = advance_change(builder.change_dir, "intake")
    assert result["leash"]["checked"] is True and result["leash"]["violations"] == []


def test_advance_with_the_leash_off_does_not_run_it(tmp_path: Path, repo_root: Path):
    from deltafuse.core.transitions import advance_change

    builder = _intake_ready(tmp_path, repo_root, "off")
    _write_orphan_src(tmp_path)
    assert "leash" not in advance_change(builder.change_dir, "intake")


def test_advance_says_when_the_envelope_could_not_be_checked(tmp_path: Path, repo_root: Path):
    """No git (or no commit) is the F11 state: the transition is not blocked for
    what the Core cannot see, but the result says it was not checked and why."""
    from deltafuse.core.transitions import advance_change

    builder = _intake_ready(tmp_path, repo_root, "enforce", git=False)
    result = advance_change(builder.change_dir, "intake")
    assert result["leash"]["checked"] is False and result["leash"]["reason"]


def test_advance_cli_prints_an_advisory_leash_finding(tmp_path: Path, repo_root: Path, capsys):
    builder = _intake_ready(tmp_path, repo_root, "advisory")
    _write_orphan_src(tmp_path)
    assert main(["advance", str(builder.change_dir), "--gate", "intake"]) == 0
    _, err = capsys.readouterr()
    assert "leash (advisory)" in err and "src/app.py" in err


def test_a_record_decide_gap_archived_is_the_humans_whatever_its_line_endings(tmp_path: Path):
    """2026-10-27, an owner's service with core.autocrlf: the base's blob is LF, the archive `decide --gap`
    moved the record into is the working tree's CRLF, and every moved Green and regression read as a
    Worker's deletion. The `decide` record names the move: the origin `deleted`, the copy by its
    line-ending-normalised content."""
    from deltafuse.core.leash import vouched_digests, vouched_path
    from deltafuse.core.receipts import content_digest
    from tests.fixtures.change_builder import record

    change = tmp_path / "docs" / "changes" / "CHG-001"
    green = change / "evidence" / "green" / "TASK-001.yaml"
    green.parent.mkdir(parents=True)
    (change / "change.yaml").write_bytes(b"id: CHG-001\nstatus: implemented\n")
    green.write_bytes(b"task: TASK-001\nresult: passed\n")
    other = change / "evidence" / "green" / "TASK-002.yaml"
    other.write_bytes(b"task: TASK-002\nresult: passed\n")
    _git_init_commit(tmp_path)

    archive = change / "reopened" / "verify.1"
    moved = archive / "evidence" / "green" / "TASK-001.yaml"
    moved.parent.mkdir(parents=True)
    moved.write_bytes(green.read_bytes().replace(b"\n", b"\r\n"))
    green.unlink()
    other.unlink()  # deleted, but not by `decide`
    record(change, "CHG-001", "decide",
           {"verdict": "gap", "status": "reopened", "rewind": "gap", "from": "implemented", "to": "analyzing",
            "archive": "docs/changes/CHG-001/reopened/verify.1"},
           {"docs/changes/CHG-001/evidence/green/TASK-001.yaml": "deleted",
            "docs/changes/CHG-001/reopened/verify.1/evidence/green/TASK-001.yaml": content_digest(moved.read_bytes())},
           by="human")

    vouched = vouched_digests(tmp_path)
    for rel in ("docs/changes/CHG-001/evidence/green/TASK-001.yaml",
                "docs/changes/CHG-001/reopened/verify.1/evidence/green/TASK-001.yaml"):
        assert vouched_path(tmp_path, rel, head=None, vouched=vouched), rel
    assert not vouched_path(tmp_path, "docs/changes/CHG-001/evidence/green/TASK-002.yaml", head=None, vouched=vouched)