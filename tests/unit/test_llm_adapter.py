"""Worker (LLM) skills bind a model; the Core selects the step."""

from pathlib import Path

import re

from deltafuse.core.steps import STEP_CONTRACTS


# 3.4 П9 (section 4.4): the protocol is written once, in `run`; a step skill holds the step's
# judgement and names no lifecycle command - the Core names the requirement and records it.
LIFECYCLE_COMMAND = re.compile(
    r"deltafuse\s+(next|done|advance|state|check-gate|coverage|archive)\b|\badvance\s+--gate\b|\bcheck-gate\b"
)


def test_step_skills_name_no_lifecycle_command(repo_root: Path):
    for step, spec in STEP_CONTRACTS.items():
        text = (repo_root / "process" / "skills" / spec["skill"] / "SKILL.md").read_text(encoding="utf-8")
        found = LIFECYCLE_COMMAND.findall(text)
        assert not found, f"{step}: names lifecycle commands {found}"
        assert "## Worker (LLM)" not in text, f"{step}: still carries the protocol section"
        assert "`/run`" in text and "binds the Worker to an LLM" in text, step
        assert "Recommend /" not in text, f"{step}: still recommends a slash command"
        assert "--status" not in text, f"{step}: names a status to set"


def test_run_skill_holds_the_protocol(repo_root: Path):
    text = (repo_root / "process" / "skills" / "run" / "SKILL.md").read_text(encoding="utf-8")
    for needle in ("deltafuse next --json", "deltafuse done", "deltafuse issue", "halt", "halt.choices",
                   "choice.command", "Do not auto-accept Decisions", "in this same session", "deltafuse leash"):
        assert needle in text, needle
    for removed in ("deltafuse advance", "deltafuse state", "check-gate", "deltafuse archive", "deltafuse coverage",
                    "--blocked"):
        assert removed not in text, removed


def test_intake_skill_forbids_provenance_yaml(repo_root: Path):
    text = (repo_root / "process" / "skills" / "intake" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    # Roadmap item 1: the Core scaffolds change.yaml; provenance stays prose.
    assert "do not write `change.yaml` yourself" in text
    assert "Provenance section" in text
    assert "CR-001" in text


def test_intake_skill_does_not_teach_src_writes(repo_root: Path):
    text = (repo_root / "process" / "skills" / "intake" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "Do not write `src/**`" in text
    for line in text.splitlines():
        if "src/" in line or "src/**" in line:
            lowered = line.lower()
            assert "do not" in lowered or "must not" in lowered, line


def test_analyze_skill_follows_the_named_requirement(repo_root: Path):
    text = (repo_root / "process" / "skills" / "analyze" / "SKILL.md").read_text(encoding="utf-8")
    for needle in ("analyzed.routing", "analyzed.slices", "analyzed.changed", "primary_capability", "CR-001"):
        assert needle in text, needle
    assert "do not write it" in text  # coverage.yaml is the Core's


def test_specify_skill_follows_the_named_slice(repo_root: Path):
    text = (repo_root / "process" / "skills" / "specify" / "SKILL.md").read_text(encoding="utf-8")
    assert "specified.slice" in text and "spec_refs" in text
    assert "the `specified` gate is the human's verdict" in text  # audit 3, A-11/B-7
    assert "status: accepted" not in text


def test_declare_and_implement_call_evidence_runner(repo_root: Path):
    declare = (repo_root / "process" / "skills" / "declare" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    implement = (repo_root / "process" / "skills" / "implement" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "deltafuse evidence" in declare
    assert "deltafuse evidence" in implement


def test_verify_leaves_the_archive_to_the_core(repo_root: Path):
    skill = (repo_root / "process" / "skills" / "verify" / "SKILL.md").read_text(encoding="utf-8")
    assert "moves the Change to `docs/archive/changes/`" in skill
    assert "Do not archive or move the Change yourself" in skill


def test_worker_skills_do_not_instruct_writing_accepted_status(repo_root: Path):
    skills = repo_root / "process" / "skills"
    for path in sorted(skills.glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        assert "status: accepted" not in text, path
        assert "status: rejected" not in text, path


def test_product_agents_template_defers_to_core(repo_root: Path):
    text = (repo_root / "process" / "templates" / "AGENTS.md").read_text(encoding="utf-8")
    assert "The Core" in text
    assert "The Worker" in text
    assert "Do not auto-accept Decisions" in text
    assert "/run" in text
    assert "halt.choices" in text
    assert "choice.command" in text
    assert "deltafuse done" in text and "deltafuse issue" in text and "--blocked" not in text
    assert "Intake MUST NOT write `src/**`" in text


def test_core_and_worker_glossary(repo_root: Path):
    en = (repo_root / "docs" / "core-and-worker.md").read_text(encoding="utf-8")
    ru = (repo_root / "docs" / "core-and-worker.ru.md").read_text(encoding="utf-8")
    assert "**Core**" in en and "**Worker**" in en
    assert "**Process** is the lifecycle we follow" in en
    assert "Human Gate is not a Worker" in en
    assert "## Through-mode" in en
    assert "**Ядро**" in ru and "**Воркер**" in ru
    assert "**Процесс** — lifecycle" in ru
    assert "Human Gate — не воркер" in ru
    assert "## Сквозной режим" in ru
