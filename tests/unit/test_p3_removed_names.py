"""3.4 П3 follow-up: nothing live still names what П3 removed.

П3 removed the Worker's test command (`-- <command>`, `--changed-path`, `workflow.test_commands`,
`workflow.evidence_timeout`), the per-task `regression` record and the verification run
(`evidence/verification/run.yaml`): the Core builds every run from `workflow.tests` and runs the
whole suite once per tree (`evidence/suite/`). The integration of П2 and П3 found the docs, the
change templates, the coverage schema and some Core code still naming them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from deltafuse.core.analyze import build_coverage_document
from deltafuse.core.context import _ROUTE_WRITE_GLOBS, PHASE_CONTRACTS
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder

GONE = (
    "--changed-path",
    "--phase regression",
    "--phase verification",
    "evidence/regression",
    "evidence/verification/run.yaml",
    "verification run",
    "проверочный прогон",
    "Regression command",
)
# A command handed to `deltafuse evidence` after `--`.
WORKER_COMMAND = re.compile(r"deltafuse evidence[^`\n]*\s--\s")


def _live_texts(repo_root: Path) -> list[Path]:
    roots = [repo_root / "docs", repo_root / "process", repo_root / "src" / "deltafuse" / "assets"]
    found = [repo_root / "tests" / "README.md", repo_root / "README.md", repo_root / "README.ru.md"]
    for root in roots:
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(repo_root).as_posix()
            if not path.is_file() or path.suffix not in {".md", ".yaml", ".yml"}:
                continue
            if rel.startswith("docs/archive/") or rel.endswith("CHANGELOG.md"):
                continue
            found.append(path)
    return found


def test_no_live_text_names_the_removed_proof(repo_root: Path):
    offenders: list[str] = []
    for path in _live_texts(repo_root):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(repo_root).as_posix()
        offenders += [f"{rel}: {gone}" for gone in GONE if gone in text]
        offenders += [f"{rel}: {m.group(0)}" for m in WORKER_COMMAND.finditer(text)]
    assert not offenders, offenders


def test_the_product_templates_name_no_removed_key(repo_root: Path):
    for base in (repo_root / "process" / "templates", repo_root / "src" / "deltafuse" / "assets" / "templates"):
        for path in base.rglob("*"):
            if path.is_file() and not path.name == "CHANGELOG.md":
                text = path.read_text(encoding="utf-8")
                for gone in ("test_commands", "evidence_timeout"):
                    assert gone not in text, (path, gone)


def test_no_write_set_names_a_regression_record():
    globs = [g for spec in PHASE_CONTRACTS.values() for g in spec.get("allowed_write", [])]
    globs += [g for found in _ROUTE_WRITE_GLOBS.values() for g in found]
    assert not [g for g in globs if "evidence/regression" in g], globs


def _decomposed(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    return MockChangeBuilder(tmp_path, change_id="CHG-390", title="Removed").step_through_decompose()


def test_a_claim_links_no_regression_or_verification_record(tmp_path: Path, repo_root: Path):
    builder = _decomposed(tmp_path, repo_root)
    for rel in ("evidence/red/TASK-001.yaml", "evidence/green/TASK-001.yaml",
                "evidence/regression/TASK-001.yaml", "evidence/verification/run.yaml"):
        (builder.change_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (builder.change_dir / rel).write_text("phase: x\n", encoding="utf-8")
    claim = build_coverage_document(builder.change_dir)["claims"]["CR-001"]
    assert claim["evidence"] == {"red": "evidence/red/TASK-001.yaml", "green": "evidence/green/TASK-001.yaml"}


@pytest.mark.parametrize("phase", ["regression", "verification"])
def test_the_coverage_schema_has_no_link_of_a_removed_record(registry, phase: str):
    claim = {"slice": "system.core", "tasks": ["TASK-001"],
             "evidence": {"green": "evidence/green/TASK-001.yaml", phase: f"evidence/{phase}/TASK-001.yaml"}}
    assert registry.validate("coverage", {"change": "CHG-001", "claims": {"CR-001": claim}})


def test_the_task_summary_says_what_the_suite_says(registry, tmp_path: Path, repo_root: Path):
    row = {"status": "implemented", "red": "failed", "green": "passed", "problems": []}
    document = {"change": "CHG-001", "claims": {}}
    assert registry.validate("coverage", {**document, "task_evidence": {"TASK-001": {**row, "suite": "x"}}}) == []
    assert registry.validate("coverage", {**document, "task_evidence": {"TASK-001": {**row, "regression": "x"}}})

    from deltafuse.core.fsm import task_evidence_summary

    builder = _decomposed(tmp_path, repo_root)
    (builder.change_dir / "evidence").mkdir(exist_ok=True)
    row = task_evidence_summary(builder.change_dir, tmp_path)["TASK-001"]
    assert "suite" in row and "regression" not in row
