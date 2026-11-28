"""Integration tests for the Core's evidence runs through the CLI (AW-12, 3.4 П3).

The Core builds every test command from the human's `workflow.tests`: `deltafuse evidence` takes no
command, writes a stamped record of what the runner's JUnit XML said, and refuses a command after
`--` without running anything.
"""

from pathlib import Path
import subprocess
import sys

import yaml

from deltafuse.core.evidence import evidence_stamp_error, run_evidence
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder
from tests.fixtures.evidence_kit import pytest_templates


def _decomposed_change(tmp_path: Path, repo_root: Path, change_id: str = "CHG-120", *, select: str = "") -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["tests"] = pytest_templates("tests")
    if select:
        data["workflow"]["tests"]["select"] = select
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_existing.py").write_text("def test_existing():\n    assert True\n", encoding="utf-8")
    return MockChangeBuilder(tmp_path, change_id=change_id, title="Evidence Integration").step_through_decompose()


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "deltafuse.cli", *args], capture_output=True, text=True,
                          encoding="utf-8")


def test_cli_evidence_suite_subprocess(tmp_path: Path, repo_root: Path):
    builder = _decomposed_change(tmp_path, repo_root, "CHG-123")
    proc = _cli("evidence", str(builder.change_dir), "--phase", "suite")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [record] = sorted((builder.change_dir / "evidence" / "suite").glob("*.yaml"))
    data = yaml.safe_load(record.read_text(encoding="utf-8"))
    assert data["phase"] == "suite" and data["task"] is None and data["role"] == "run"
    assert data["tests"]["passed"] == ["tests.test_existing::test_existing"]
    assert evidence_stamp_error(data, tmp_path) is None


def test_cli_evidence_refuses_a_command_and_runs_nothing(tmp_path: Path, repo_root: Path):
    builder = _decomposed_change(tmp_path, repo_root, "CHG-124")
    marker = tmp_path / "ran.txt"
    proc = _cli("evidence", str(builder.change_dir), "--phase", "red", "--task", "TASK-001", "--",
                sys.executable, "-c", f"open({str(marker)!r}, 'w')")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "workflow.tests" in proc.stdout + proc.stderr and not marker.exists()


def test_red_is_read_from_the_runners_own_report_whatever_the_template_prints(tmp_path: Path, repo_root: Path):
    """52 of 89 refusals on 2026-09-23 came from the Worker's `--tb=` choice: the Core adds `--tb=long`
    last, so a template's own `--tb=no` does not decide how the evidence reads (owner's decision 6)."""
    py = Path(sys.executable).as_posix()
    builder = _decomposed_change(tmp_path, repo_root, "CHG-125", select=f"{py} -m pytest --tb=no {{tests}}")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "limiter.py").write_text("def penalty(seconds):\n    raise NotImplementedError\n",
                                                encoding="utf-8")
    (tmp_path / "tests" / "test_task_001.py").write_text(
        "import sys\nsys.path.insert(0, 'src')\nimport limiter\n\n\n"
        "def test_penalty_seconds_is_accepted():\n    assert limiter.penalty(30) == 30\n", encoding="utf-8")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert outcome.authentic, outcome.errors
    assert outcome.payload["tests"]["cases"][0]["frame"] == "src/limiter.py:2"
    assert outcome.payload["command"].endswith("--tb=long -p no:cacheprovider")


def test_a_test_that_cannot_run_is_not_red(tmp_path: Path, repo_root: Path):
    builder = _decomposed_change(tmp_path, repo_root, "CHG-126")
    (tmp_path / "tests" / "test_task_001.py").write_text(
        "def test_needs_clock(clock):\n    assert clock.now() == 0\n", encoding="utf-8")
    outcome = run_evidence(builder.change_dir, phase="red", task="TASK-001")
    assert not outcome.authentic and outcome.payload["red"] == "not-run"
