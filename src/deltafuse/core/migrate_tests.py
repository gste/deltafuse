"""`workflow.test_commands` and `workflow.evidence_timeout` of 3.3 to `workflow.tests` (3.4 П3, section 11).

Hard switch: the Core 3.4 refuses a config with the old keys and names the block to write; `init --force`
writes it itself when the old config holds one command of a known kind:

* `mvn ... test` / `./mvnw ... verify` - `kind: maven`, `suite` the command, `select` the command plus
  `-Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}`;
* `gradle ... test` / `./gradlew ... check` - `kind: gradle`, `select` the command plus `{tests}`;
* pytest in any spelling (`pytest`, `python -m pytest`, `uv run pytest`) - `kind: pytest`, `select` the
  command plus `{tests}`;
* `evidence_timeout` - `tests.timeout`.

Several commands, or one of another kind, are refused: the human writes the block.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

OLD_KEYS = ("test_commands", "evidence_timeout")
_JVM_GOALS = frozenset({"test", "verify", "check", "integration-test", "build"})


def _head(word: str) -> str:
    name = Path(word.replace("\\", "/")).name.lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def templates_for_command(command: str) -> dict[str, Any] | None:
    """The templates one 3.3 test command translates to, or None when its kind is not known."""
    from deltafuse.core.test_runs import split_command

    words = list(split_command(command))
    if not words:
        return None
    head = _head(words[0])
    goals = {w.split(":")[-1].lower() for w in words[1:] if not w.startswith("-")}
    if head in ("mvn", "mvnw") and goals & _JVM_GOALS:
        return {"kind": "maven", "suite": command,
                "select": f"{command} -Dsurefire.failIfNoSpecifiedTests=false -Dtest={{tests}}"}
    if head in ("gradle", "gradlew") and goals & _JVM_GOALS:
        return {"kind": "gradle", "suite": command, "select": f"{command} {{tests}}"}
    if any(_head(w) in ("pytest", "py.test") for w in words[:4]) or re.search(r"(?:^|\s)-m\s+pytest(?:\s|$)", command):
        return {"kind": "pytest", "suite": command, "select": f"{command} {{tests}}"}
    return None


def migrated_tests(workflow: dict[str, Any], product_root: Path | str) -> tuple[dict[str, Any] | None, str]:
    """(`workflow.tests` for a 3.3 `workflow`, why not) - the block, or None and the reason."""
    from deltafuse.core.test_runs import default_templates

    commands = workflow.get("test_commands")
    timeout = workflow.get("evidence_timeout")
    if commands is None:
        tests = default_templates(product_root)
    elif not isinstance(commands, list) or len(commands) != 1 or not isinstance(commands[0], str):
        return None, ("workflow.test_commands holds several commands (or not one string); which one is the whole "
                      "suite and how a task's tests are selected is the human's to say")
    else:
        tests = templates_for_command(commands[0].strip())
        if tests is None:
            return None, (f"workflow.test_commands holds `{commands[0]}`, which is not a Maven, Gradle or pytest "
                          "command the Core can build a test selection from")
    tests = dict(tests)
    tests.setdefault("check", "python {script}")
    if isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0:
        tests["timeout"] = timeout
    return tests, ""


def block_text(tests: dict[str, Any]) -> str:
    """The `tests:` block as it is written under `workflow:` (two spaces in)."""
    lines = ["  tests:"]
    for key, value in tests.items():
        shown = value if isinstance(value, int) or key == "kind" else f'"{value}"'
        lines.append(f"    {key}: {shown}")
    return "\n".join(lines) + "\n"


def removed_keys_message(workflow: dict[str, Any], product_root: Path | str) -> str:
    tests, why = migrated_tests(workflow, product_root)
    keys = " and ".join(f"workflow.{k}" for k in OLD_KEYS if k in workflow)
    base = (f"config.yaml: {keys} were removed in 3.4: the Core builds every test command from `workflow.tests` "
            "(kind, suite, select)")
    if tests is None:
        return base + f"; {why}. Write the block by hand (`deltafuse init --force` cannot)"
    return base + "; for this product:\nworkflow:\n" + block_text(tests) + "(`deltafuse init --force` writes it)"


def rewrite_config_text(text: str, product_root: Path | str) -> tuple[str, list[str], list[str]]:
    """(new text, notes, errors): the config with the old keys replaced by `workflow.tests`. The text is
    edited line by line so the rest of the file (comments, the version markers) stays as written."""
    import yaml

    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as ex:
        return text, [], [f"config.yaml is not valid YAML: {ex}"]
    workflow = data.get("workflow") if isinstance(data, dict) else None
    if not isinstance(workflow, dict) or not any(k in workflow for k in OLD_KEYS):
        return text, [], []
    if "tests" in workflow:
        return text, [], [f"config.yaml declares workflow.tests beside {', '.join(k for k in OLD_KEYS if k in workflow)}:"
                          " remove the old keys by hand"]
    tests, why = migrated_tests(workflow, product_root)
    if tests is None:
        return text, [], [removed_keys_message(workflow, product_root)]
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_workflow = False
    skipping = False
    for line in lines:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if re.match(r"^workflow:\s*(#.*)?$", line):
            in_workflow = True
            out.append(line)
            out.extend(block_text(tests).rstrip("\n").split("\n"))
            continue
        if in_workflow and line and indent == 0 and not stripped.startswith("#"):
            in_workflow = False
        if in_workflow and indent == 2 and re.match(r"^(test_commands|evidence_timeout)\s*:", stripped):
            skipping = True
            continue
        if skipping and (indent > 2 or (stripped.startswith("-") and indent >= 2)) and line.strip():
            continue
        skipping = False
        out.append(line)
    notes = [f"config.yaml: workflow.{k} -> workflow.tests" for k in OLD_KEYS if k in workflow]
    notes.append("workflow.tests: " + ", ".join(f"{k}: {v}" for k, v in tests.items()))
    return "\n".join(out), notes, []
