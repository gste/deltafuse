"""`deltafuse evidence`: the Core runs the task's tests from `workflow.tests` and stamps the record.

3.4 П3: the Worker writes no test command; Red is judged per test from the runner's JUnit XML
(core/junit.py), Green runs the frozen tests on their own. The cases here are the ones the 3.3
runner was pinned on, on the new path; tests/unit/test_p3_*.py hold the rest.
"""

from pathlib import Path

import pytest
import yaml

from deltafuse.core.evidence import EvidenceRunError, run_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder
from tests.fixtures.evidence_kit import pytest_templates


def _decomposed(tmp_path: Path, repo_root: Path, change_id: str = "CHG-020") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["tests"] = pytest_templates("tests")
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Evidence runner").step_through_decompose()


def _test(tmp_path: Path, body: str, name: str = "test_task_001.py") -> Path:
    path = tmp_path / "tests" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_run_evidence_red_behavioral(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-020")
    _test(tmp_path, "def test_x():\n    assert False, 'not implemented'\n")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["result"] == "expected-failure" and outcome.payload["red"] == "authentic"
    assert outcome.payload["exit_code"] != 0
    assert outcome.payload["recorded_by"] == "deltafuse-evidence"
    assert str(outcome.payload["recorded_sha256"]).startswith("sha256:")
    assert check_gate(builder.change_dir, "declared") == []


@pytest.mark.parametrize("body", [
    "def test_x(:\n    pass\n",  # a syntax error: the file is not collected
    "from not_written_yet import thing\n\ndef test_x():\n    assert thing()\n",  # a module-level import fails
])
def test_a_test_that_cannot_be_collected_is_not_red(tmp_path: Path, repo_root: Path, body: str):
    builder = _decomposed(tmp_path, repo_root, "CHG-021")
    _test(tmp_path, body)
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert not outcome.authentic
    assert outcome.payload["red"] == "not-run", outcome.payload
    assert any("not-run" in e or "could not run" in e for e in check_gate(builder.change_dir, "declared"))


def test_run_evidence_red_reading_a_private_attribute_is_authentic(tmp_path: Path, repo_root: Path):
    """3.4 П3 step 1 (owner's decision 4): Red is judged by behaviour, not by what the test reads."""
    builder = _decomposed(tmp_path, repo_root, "CHG-023")
    _test(tmp_path, "def test_x():\n    limiter = type('L', (), {})()\n    limiter._blocked_until = {'u': 0.0}\n"
                    "    assert limiter._blocked_until == {}\n")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert outcome.authentic, outcome.errors
    assert not any("private" in e for e in check_gate(builder.change_dir, "declared"))


def test_run_evidence_already_green(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-024")
    _test(tmp_path, "def test_x():\n    assert True\n")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert outcome.authentic
    assert outcome.payload["result"] == "already-green" and outcome.payload["exit_code"] == 0


def test_run_evidence_green_records_base_revision(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-025")
    from deltafuse.core.gates import fold

    status_before = fold(builder.change_dir).last_gate  # 3.4 П9: evidence records no gate
    product = tmp_path / "src" / "core.py"
    product.parent.mkdir(parents=True, exist_ok=True)
    product.write_text("DONE = False\n", encoding="utf-8")
    _test(tmp_path, "import sys\nsys.path.insert(0, 'src')\nimport core\n\ndef test_done():\n"
                    "    assert core.DONE, 'not implemented'\n")
    red = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert red.payload["result"] == "expected-failure", red.errors
    product.write_text("DONE = True\n", encoding="utf-8")
    outcome = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["result"] == "passed"
    assert str(outcome.payload["base_revision"]).startswith("sha256:")
    assert fold(builder.change_dir).last_gate == status_before


def test_handwritten_red_yaml_fails_targeting(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-040")
    red_dir = builder.change_dir / "evidence" / "red"
    red_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 4, "change": "CHG-040", "task": "TASK-001", "phase": "red",
        "timestamp": "2026-09-05T12:00:00Z", "command": "python -m pytest tests/test_task_001.py", "exit_code": 1,
        "result": "expected-failure", "red": "authentic", "summary": "Hand-written without a kernel stamp",
        "changed_paths": ["tests/test_task_001.py"], "spec_status": "unchanged",
        "tests": {"source": "pytest", "failed": ["tests.test_task_001::test_x"]},
    }
    from deltafuse.core.schemas import SchemaRegistry

    assert SchemaRegistry().validate("evidence", payload) == []
    (red_dir / "TASK-001.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    errs = check_gate(builder.change_dir, "declared")
    assert any("not stamped by deltafuse evidence" in e for e in errs)


def test_tampered_evidence_stamp_fails_targeting(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-041")
    _test(tmp_path, "def test_x():\n    assert False, 'not implemented'\n")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert check_gate(builder.change_dir, "declared") == []
    payload = dict(outcome.payload)
    payload["exit_code"] = 0
    payload["result"] = "already-green"
    payload["summary"] = "Edited by eye after the kernel stamp"
    outcome.dest.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    errs = check_gate(builder.change_dir, "declared")
    assert any("stamp does not match the recorded payload" in e for e in errs)


@pytest.mark.parametrize("phase", ["regression", "verification"])
def test_the_old_phases_are_gone(tmp_path: Path, repo_root: Path, phase: str):
    """3.4 П3: one suite run per tree (`--phase suite`, or the Core's own in `done`), no record per task."""
    builder = _decomposed(tmp_path, repo_root, "CHG-050")
    with pytest.raises(EvidenceRunError, match="suite"):
        run_evidence(builder.change_dir, phase=phase, task="TASK-001")


def test_a_command_from_the_worker_is_refused_and_nothing_runs(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root, "CHG-051")
    marker = tmp_path / "ran.txt"
    with pytest.raises(EvidenceRunError, match="workflow.tests"):
        run_evidence(builder.change_dir, phase="red", task="TASK-001",
                     argv=["python", "-c", f"open({str(marker)!r}, 'w')"])
    assert not marker.exists()
    assert not (builder.change_dir / "evidence" / "red" / "TASK-001.yaml").exists()


def test_core_changed_paths_hold_only_the_workers_changes(tmp_path: Path):
    """q0 run 20260921T081038Z: the Core-derived dirty set also held the Core's
    own journals, interpreter caches and the evidence file `deltafuse evidence`
    had just written, and the Worker was told to list them. 3.4 П2: the set is the
    manifests' - the Change's own write set changed since its step began."""
    from deltafuse.core import manifest, receipts, writeset

    def write(rel: str, text: str = "x\n") -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    write(".deltafuse/config.yaml", "schema_version: 3\nworkflow: {}\n")
    write("src/core.py")
    write("src/other.py")
    change = tmp_path / "docs" / "changes" / "CHG-001-x"
    write("docs/changes/CHG-001-x/change.yaml", "id: CHG-001-x\n")
    ws = {**writeset.initial(), "initial": False, "paths": ["src/core.py"], "spec": [], "tests": ["src/**", "tests/**"]}
    receipts.append(change, change="CHG-001-x", kind="gate", act={"gate": "decomposed", "write_set": ws},
                    tree=manifest.record_tree(tmp_path, change, write_set=ws))

    write("src/core.py", "y\n")
    write("src/other.py", "y\n")  # not this Change's: the scope judges it
    write("tests/test_core.py")
    write(".deltafuse/transitions.jsonl", "{}\n{}\n")
    write("src/__pycache__/core.cpython-312.pyc")
    write("tests/.pytest_cache/v/cache/lastfailed", "{}\n")
    write("docs/changes/CHG-001-x/evidence/red/TASK-001.yaml", "phase: red\n")
    write("docs/changes/CHG-001-x/tasks/TASK-001.md")
    paths = sorted(p.replace("\\", "/") for p in writeset.phase_changed_paths(tmp_path, change))
    # The Change's own files are its bookkeeping (q0 run M03 20260921T215701Z:
    # task files rewritten by `state` and coverage.yaml were demanded).
    assert paths == ["src/core.py", "tests/test_core.py"]


def test_rewriting_the_frozen_red_oracle_does_not_produce_green(tmp_path: Path, repo_root: Path):
    """F4: Green was matched to Red by test *name* alone, so weakening the assertion during Implement
    produced an authentic Green over a product nobody had changed. Red freezes the oracle."""
    builder = _decomposed(tmp_path, repo_root, "CHG-102")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "core.py").write_text("def cooldown():\n    return 0\n", encoding="utf-8")
    oracle = (
        "import pathlib, sys\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))\n"
        "from core import cooldown\n\n\n"
        "def test_cooldown():\n    assert cooldown() >= 30\n"
    )
    test_file = _test(tmp_path, oracle)
    red = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert red.payload["result"] == "expected-failure"
    assert red.payload["red_oracle_tests"]["tests"][0]["test"] == "test_cooldown"
    builder._core_advance("declared")

    test_file.write_text(oracle.replace(">= 30", ">= 0"), encoding="utf-8")  # rewrite the oracle, not the product
    green = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert not green.authentic
    assert any("frozen Red oracle" in e for e in green.errors), green.errors
    assert any("frozen Red oracle" in e for e in check_gate(builder.change_dir, "implemented"))

    test_file.write_text(oracle, encoding="utf-8")
    (tmp_path / "src" / "core.py").write_text("def cooldown():\n    return 30\n", encoding="utf-8")
    honest = run_evidence(builder.change_dir, phase="green", task="TASK-001")
    assert honest.authentic, honest.errors
    assert not any("frozen Red oracle" in e for e in check_gate(builder.change_dir, "implemented"))
