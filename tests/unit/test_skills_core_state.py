"""Pinned wording of the Worker skills: no hand-written lifecycle state, the lifecycle only
through `/run`'s `next` and `done`, and no instruction that reads as the opposite of the
Core's actual contract (V3-FIX-010, V3-FIX-011, audit F16-F18; 3.4 П9 step 7)."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / "process" / "skills"
DOCS_DIR = REPO_ROOT / "docs"

STEP_SKILLS = ("intake", "analyze", "specify", "decompose", "declare", "implement", "verify")

# Imperative hand-write patterns: an instruction to set a status directly.
HAND_WRITE_PATTERNS = [
    re.compile(r"(?i)set (this |the )?(task|change|slice)[^.\n]*status"),
    re.compile(r"(?i)set (task|change|slice)s?[^.\n]*\bto[^.\n]*`?(declared|implemented|verified|specified|specification-proposed)`?"),
    re.compile(r"(?i)status:\s*(declared|implemented|verified|specified)`?"),
]


def test_skills_do_not_instruct_hand_status_writes() -> None:
    """3.4 П9: no status is stored, so no skill sets one - by hand or by a command."""
    offenders: list[str] = []
    for skill in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        text = skill.read_text(encoding="utf-8")
        for pattern in HAND_WRITE_PATTERNS:
            for match in pattern.finditer(text):
                line_start = text.rfind("\n", 0, match.start()) + 1
                line_end = text.find("\n", match.end())
                line = text[line_start: line_end if line_end != -1 else len(text)]
                offenders.append(f"{skill.parent.name}: {line.strip()}")
    assert not offenders, "skills instruct setting a status:\n" + "\n".join(offenders)


# The commands a step skill may name: content writers only, and the Worker's `issue` (3.4 П5). `next`, `done`,
# `decide` and `return` are `/run`'s (the protocol is written once) or the human's.
STEP_SKILL_COMMANDS = {
    "intake": {"new", "artifact", "issue"},
    "analyze": {"artifact", "capability", "issue"},
    "specify": {"artifact", "issue"},
    "decompose": {"artifact", "issue"},
    "declare": {"evidence", "issue"},
    "implement": {"evidence", "issue"},
    "verify": {"evidence", "issue"},
}


def test_skill_core_command_contract() -> None:
    """V3-FIX-011 / F15, re-stated for 3.4: a step skill names only the content commands of
    its step; the lifecycle (`next`, `done`) and the human's `decide` live in `/run`."""
    for skill, allowed in STEP_SKILL_COMMANDS.items():
        text = (SKILLS_DIR / skill / "SKILL.md").read_text(encoding="utf-8")
        named = set(re.findall(r"deltafuse ([a-z][a-z-]*)", text))
        assert named <= allowed, f"{skill}: names {sorted(named - allowed)}"


def test_run_skill_holds_one_done_loop() -> None:
    """Through-mode stays generic: `done` answers like `next`, never one call per gate name."""
    text = (SKILLS_DIR / "run" / "SKILL.md").read_text(encoding="utf-8")
    assert "deltafuse next --json" in text
    assert "deltafuse done <path>" in text
    assert "--gate" not in text
    for gate in ("intake", "analyzed", "specified", "decomposed", "declared", "implemented", "converged"):
        assert f"done <path> {gate}" not in text and f"--gate {gate}" not in text


def test_red_rules_say_which_cli_exits_zero() -> None:
    """F16: an authentic Red is two exit codes, and "CLI exit 0" named both.

    `deltafuse evidence` exits 0 because it recorded the run; the test command
    exits non-zero because the behavior is missing (red_is_authentic). A Worker
    reading "Require CLI exit 0" as the test command's code has to make the
    oracle pass in Declare to get it.
    """
    # 3.4 П3: the Core runs the tests and reads each one; the skill says what Red is and what the
    # refusal names, and that the Worker passes no command.
    declare = (SKILLS_DIR / "declare" / "SKILL.md").read_text(encoding="utf-8")
    assert "Require CLI exit 0" not in declare
    rule = [line for line in declare.splitlines() if "Red is a test that fails on an assertion" in line]
    assert rule, "declare: no rule names authentic Red"
    assert "`deltafuse evidence` exits non-zero" in rule[0] and "path:line" in rule[0]
    assert "with no command" in declare

    implement = (SKILLS_DIR / "implement" / "SKILL.md").read_text(encoding="utf-8")
    assert "CLI exit 0 is required" not in implement
    rule = [line for line in implement.splitlines() if "--phase green" in line]
    assert rule, "implement: no rule covers Green"
    assert "with no command" in rule[0] and "allowed_paths" in rule[0]

    for name, stale, says in (("workflow.md", "Authentic Red is CLI exit 0", "Ask the Core for Red"),
                              ("workflow.ru.md", "Authentic Red — exit 0 у CLI", "Red просит ядро")):
        text = (DOCS_DIR / name).read_text(encoding="utf-8")
        assert stale not in text, name
        rule = [line for line in text.splitlines() if says in line]
        assert rule and "deltafuse evidence" in rule[0] and "--phase red" in rule[0], name


def test_converged_closes_without_a_second_command() -> None:
    """F17, re-stated for 3.4: archiving used to apply only after a separate `advance` to
    `converged`, and the Worker list that said "after the gate passes, archive" sent the Worker
    into the refusal. Now `done` records `converged` and closes the Change in the same call,
    and Verify neither archives nor moves it."""
    verify = (SKILLS_DIR / "verify" / "SKILL.md").read_text(encoding="utf-8")
    assert "deltafuse archive" not in verify and "deltafuse advance" not in verify
    assert "the Core closes it" in verify

    for name, heading in (("workflow.md", "### Archiving"),
                          ("workflow.ru.md", "### Архивация")):
        section = (DOCS_DIR / name).read_text(encoding="utf-8").split(heading, 1)[1]
        section = section.split("\n---\n", 1)[0]
        assert "deltafuse done <change-dir>" in section, name
        assert "deltafuse archive" not in section and "deltafuse advance" not in section, name


def test_run_stops_at_a_refusal_only_the_human_answers() -> None:
    """F18: "fix the listed errors and run it again" looped on a refusal that is not the
    Worker's to fix - an unresolved blocking Decision, a capability still `draft`. 3.4: such a
    refusal is a `halt` (the requirement's owner is the human), and `/run` stops there."""
    text = (SKILLS_DIR / "run" / "SKILL.md").read_text(encoding="utf-8")
    rule = [line for line in text.splitlines() if "exit 1 with `errors`" in line]
    assert rule, "run: no rule for a refusal the Worker fixes"
    assert "exit 1 with a `halt`" in rule[0]
    assert re.search(r"`blocked`: stop", text)
    assert "Wait. Do not pick." in text
    specify = (SKILLS_DIR / "specify" / "SKILL.md").read_text(encoding="utf-8")
    assert "fix the listed errors and run it again" not in specify
