"""F4 follow-up: the Red oracle is frozen per failed test, not per file.

The first freeze hashed the whole test file Red declared, so any edit of that
file read as a rewritten oracle - including the regression test Implement is
told it may add, and the second task's Red written into the same file. Since 3.4 П3 the Core runs
the tests itself: Red on the files written since `decomposed`, Green on the frozen tests alone.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from deltafuse.core.evidence import run_evidence
from deltafuse.core.fsm import check_gate
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder
from tests.fixtures.evidence_kit import pytest_templates

HEADER = (
    "import sys\n"
    "sys.path.insert(0, 'src')\n"
    "from limiter import cooldown\n"
)

RED_TEST = (
    "\n\ndef test_cooldown_is_at_least_thirty():\n"
    "    assert cooldown() >= 30\n"
)


def _product(tmp_path: Path, repo_root: Path, change_id: str, tasks: list[str]) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["tests"] = pytest_templates("tests")
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    builder = (
        MockChangeBuilder(tmp_path, change_id=change_id, title="Frozen oracle")
        .step_intake()
        .step_analyze()
        .step_specify()
        .step_decompose([{"id": t, "slice": "system.core", "depends_on": [],
                          "allowed_paths": ["src/limiter.py", "tests/test_limiter.py"]} for t in tasks])
    )
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "limiter.py").write_text(
        "def cooldown():\n    return 0\n\n\ndef burst():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir(exist_ok=True)
    return builder


def _frozen(errors: list[str]) -> list[str]:
    return [e for e in errors if "frozen Red oracle" in e]


def _fix_product(tmp_path: Path) -> None:
    (tmp_path / "src" / "limiter.py").write_text(
        "def cooldown():\n    return 30\n\n\ndef burst():\n    return 5\n", encoding="utf-8"
    )


def test_a_regression_test_added_to_the_red_file_is_not_an_oracle_rewrite(
    tmp_path: Path, repo_root: Path
):
    builder = _product(tmp_path, repo_root, "CHG-160", ["TASK-001"])
    test_file = tmp_path / "tests" / "test_limiter.py"
    test_file.write_text(HEADER + RED_TEST, encoding="utf-8")
    red = run_evidence(
        builder.change_dir, phase="red", task="TASK-001",
    )
    assert red.authentic, red.errors
    builder._core_advance("declared")

    # Implement: fix the product and add the regression test the skill allows.
    _fix_product(tmp_path)
    test_file.write_text(
        HEADER + RED_TEST
        + "\n\ndef test_cooldown_is_not_absurd():\n    assert cooldown() < 3600\n",
        encoding="utf-8",
    )
    green = run_evidence(
        builder.change_dir, phase="green", task="TASK-001",
    )
    assert green.authentic, green.errors
    assert _frozen(green.errors) == []

    assert _frozen(check_gate(builder.change_dir, "implemented")) == []


def test_two_tasks_declaring_into_one_test_file_do_not_freeze_each_other(
    tmp_path: Path, repo_root: Path
):
    builder = _product(tmp_path, repo_root, "CHG-161", ["TASK-001", "TASK-002"])
    test_file = tmp_path / "tests" / "test_limiter.py"

    test_file.write_text(HEADER + RED_TEST, encoding="utf-8")
    red1 = run_evidence(
        builder.change_dir, phase="red", task="TASK-001",
    )
    assert red1.authentic, red1.errors

    # The second task's Declare writes its Red into the same file.
    test_file.write_text(
        HEADER.replace("import cooldown", "import burst, cooldown") + RED_TEST
        + "\n\ndef test_burst_is_five():\n    assert burst() == 5\n",
        encoding="utf-8",
    )
    red2 = run_evidence(
        builder.change_dir, phase="red", task="TASK-002",
    )
    assert red2.authentic, red2.errors
    builder._core_advance("declared")

    _fix_product(tmp_path)
    for task in ("TASK-001", "TASK-002"):
        green = run_evidence(
            builder.change_dir, phase="green", task=task,
        )
        assert green.authentic, (task, green.errors)
    assert _frozen(check_gate(builder.change_dir, "implemented")) == []


def test_weakening_the_frozen_test_is_still_refused_and_names_it(tmp_path: Path, repo_root: Path):
    builder = _product(tmp_path, repo_root, "CHG-162", ["TASK-001"])
    test_file = tmp_path / "tests" / "test_limiter.py"
    test_file.write_text(HEADER + RED_TEST, encoding="utf-8")
    red = run_evidence(
        builder.change_dir, phase="red", task="TASK-001",
    )
    assert red.authentic, red.errors
    assert "red_oracle" not in red.payload
    assert [t["test"] for t in red.payload["red_oracle_tests"]["tests"]] == [
        "test_cooldown_is_at_least_thirty"
    ]
    builder._core_advance("declared")

    test_file.write_text((HEADER + RED_TEST).replace(">= 30", ">= 0"), encoding="utf-8")
    green = run_evidence(
        builder.change_dir, phase="green", task="TASK-001",
    )
    assert not green.authentic
    named = "tests/test_limiter.py::test_cooldown_is_at_least_thirty changed"
    assert any("frozen Red oracle" in e and named in e for e in green.errors), green.errors

    errs = _frozen(check_gate(builder.change_dir, "implemented"))
    assert errs and named in errs[0], errs


def test_a_green_that_passes_only_because_another_test_patched_the_product_is_refused(
    tmp_path: Path, repo_root: Path
):
    """What the freeze cannot see at rest: a new test in the same file, run
    first, patches the product module the frozen test calls. The frozen test's
    source is intact and the full run passes; run alone, it does not."""
    builder = _product(tmp_path, repo_root, "CHG-163", ["TASK-001"])
    test_file = tmp_path / "tests" / "test_limiter.py"
    oracle = (
        "import sys\nsys.path.insert(0, 'src')\nimport limiter\n"
        "\n\ndef test_cooldown_is_at_least_thirty():\n    assert limiter.cooldown() >= 30\n"
    )
    test_file.write_text(oracle, encoding="utf-8")
    red = run_evidence(
        builder.change_dir, phase="red", task="TASK-001",
    )
    assert red.authentic, red.errors
    builder._core_advance("declared")

    test_file.write_text(
        oracle.replace(
            "\n\ndef test_cooldown",
            "\n\ndef test_a_setup():\n    limiter.cooldown = lambda: 30\n\n\ndef test_cooldown",
        ),
        encoding="utf-8",
    )
    green = run_evidence(
        builder.change_dir, phase="green", task="TASK-001",
    )
    assert _frozen(green.errors) == []  # the source of the oracle is intact
    # Green runs the frozen tests and nothing else (3.4 П3): the neighbour that patches the product
    # does not run, so the oracle fails on the unchanged product.
    assert "test_a_setup" not in green.payload["command"]
    assert green.payload["tests"]["failed"] == ["tests.test_limiter::test_cooldown_is_at_least_thirty"]
    assert not green.authentic
    assert any("did not pass the tests Red froze" in e for e in green.errors), green.errors
    errs = check_gate(builder.change_dir, "implemented")
    assert any("did not pass the tests Red froze" in e for e in errs), errs

    # Fixing the product instead closes it, the extra test may stay.
    _fix_product(tmp_path)
    green = run_evidence(
        builder.change_dir, phase="green", task="TASK-001",
    )
    assert green.authentic, green.errors
    assert not [e for e in check_gate(builder.change_dir, "implemented") if "Red froze" in e]
