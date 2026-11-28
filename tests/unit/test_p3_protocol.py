"""3.4 П3 step 8: `next --json` shows the run the Core will make (B-11); no skill hands out a test command."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from deltafuse.core.evidence import run_evidence
from deltafuse.core.protocol import next_payload
from tests.fixtures.evidence_kit import write
from tests.unit.test_p3_red import python_product

SKILLS = ("declare", "implement", "verify", "run", "decompose", "specify", "analyze", "intake")


def test_next_shows_the_red_run_with_the_tests_it_selects(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "def test_x():\n    assert False\n")
    data, _ = next_payload(builder.change_dir)
    assert data["requirement"]["id"] == "declared.red"
    run = data["run"]
    assert run["template"] == "select" and run["tests"] == ["tests/test_task_001.py"]
    assert "tests/test_task_001.py" in run["command"] and "--junitxml=.deltafuse/tmp/junit-red-TASK-001.xml" in run["command"]
    assert isinstance(run["timeout"], int)


def test_next_shows_the_green_run_of_the_frozen_tests(tmp_path: Path, repo_root: Path):
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    builder._core_advance("declared")
    data, _ = next_payload(builder.change_dir)
    assert data["requirement"]["id"] == "implemented.green"
    assert data["run"]["tests"] == ["tests/test_task_001.py::test_adds"]
    assert data["do"] == [f"deltafuse evidence {data['path']} --phase green --task TASK-001", f"deltafuse done {data['path']}"]


def test_a_core_requirement_shows_the_suite_and_only_done(tmp_path: Path, repo_root: Path):
    write(tmp_path / "tests" / "test_base.py", "def test_base():\n    assert True\n")
    builder = python_product(tmp_path, repo_root)
    write(tmp_path / "tests" / "test_task_001.py", "import calc\n\ndef test_adds():\n    assert calc.add(2, 3) == 5\n")
    assert run_evidence(builder.change_dir, phase="red", task="TASK-001").authentic
    builder._core_advance("declared")
    write(tmp_path / "src" / "calc.py", "def add(a, b):\n    return a + b\n")
    assert run_evidence(builder.change_dir, phase="green", task="TASK-001").authentic
    data, _ = next_payload(builder.change_dir)
    assert data["requirement"] == {"id": "implemented.suite", "owner": "core", "unit": None}
    assert data["run"]["template"] == "suite" and data["do"] == [f"deltafuse done {data['path']}"]


def test_a_requirement_without_a_run_has_no_run_key(tmp_path: Path, repo_root: Path):
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-301").step_intake()
    data, _ = next_payload(builder.change_dir)
    assert "run" not in data


@pytest.mark.parametrize("skill", SKILLS)
def test_no_skill_hands_out_a_test_command(repo_root: Path, skill: str):
    for base in (repo_root / "process" / "skills", repo_root / "src" / "deltafuse" / "assets" / "skills"):
        text = (base / skill / "SKILL.md").read_text(encoding="utf-8")
        assert not re.search(r"deltafuse evidence[^`\n]*--(?:\s|$)", text), (base, skill)
        for gone in ("test_commands", "evidence_timeout", "--phase regression", "--phase verification",
                     "failure_category", "--changed-path"):
            assert gone not in text, (base, skill, gone)


def test_the_bench_counts_red_refusals_by_what_the_core_read():
    from deltafuse.bench.journal import collect_attempts, summarize_journal

    events = [
        {"seq": 1, "cmd": "evidence", "phase": "red", "ok": False, "red": "test-code"},
        {"seq": 2, "cmd": "evidence", "phase": "red", "ok": False, "red": "test-code"},
        {"seq": 3, "cmd": "evidence", "phase": "red", "ok": False, "red": "outside"},
        {"seq": 4, "cmd": "evidence", "phase": "red", "ok": True, "red": "authentic"},
    ]
    assert collect_attempts(events)["red_refusals"] == {"outside": 1, "test-code": 2}
    assert summarize_journal(events)["evidence"]["red_refusals"] == {"outside": 1, "test-code": 2}
