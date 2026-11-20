"""3.4 П3 step 9: the configuration's hard switch (section 11).

The Core 3.4 refuses `workflow.test_commands` and `workflow.evidence_timeout` and names the block for
this product; `init --force` writes `workflow.tests` itself from one command of a known kind.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from deltafuse.core.config import validate_config
from deltafuse.core.installer import InstallationError, install
from deltafuse.core.migrate_tests import rewrite_config_text, templates_for_command


@pytest.mark.parametrize("command, kind, select", [
    ("mvn -B test", "maven", "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"),
    ("./mvnw -q verify", "maven", "./mvnw -q verify -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"),
    ("./gradlew test --rerun", "gradle", "./gradlew test --rerun {tests}"),
    ("pytest -q", "pytest", "pytest -q {tests}"),
    ("python -m pytest tests", "pytest", "python -m pytest tests {tests}"),
    ("uv run pytest", "pytest", "uv run pytest {tests}"),
])
def test_one_command_of_a_known_kind_translates(command, kind, select):
    tests = templates_for_command(command)
    assert tests == {"kind": kind, "suite": command, "select": select}


@pytest.mark.parametrize("command", ["npm test", "python run_tests.py", "mvn -B compile"])
def test_an_unknown_command_does_not(command):
    assert templates_for_command(command) is None


def _installed(root: Path, repo_root: Path, workflow: dict) -> Path:
    install(target_dir=root, framework_root=repo_root)
    config = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"].pop("tests", None)
    data["workflow"].update(workflow)
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return config


def test_the_core_refuses_the_old_keys_with_the_block_for_this_product(tmp_path: Path, repo_root: Path):
    _installed(tmp_path, repo_root, {"test_commands": ["mvn -B test"], "evidence_timeout": 600})
    errors = validate_config(tmp_path)
    [error] = [e for e in errors if "removed in 3.4" in e]
    assert "workflow.test_commands and workflow.evidence_timeout" in error
    assert 'select: "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}"' in error
    assert "timeout: 600" in error


def test_init_force_translates_a_3_3_product_with_one_maven_command(tmp_path: Path, repo_root: Path):
    """The owner's services: `test_commands: [mvn -B test]`, no `evidence_timeout`."""
    config = _installed(tmp_path, repo_root, {"test_commands": ["mvn -B test"]})
    text = config.read_text(encoding="utf-8")
    assert "test_commands" in text
    install(target_dir=tmp_path, framework_root=repo_root, force=True)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert "test_commands" not in data["workflow"]
    assert data["workflow"]["tests"] == {
        "kind": "maven", "suite": "mvn -B test",
        "select": "mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}", "check": "python {script}"}
    assert validate_config(tmp_path) == []


def test_init_force_refuses_two_commands_and_asks_for_the_block(tmp_path: Path, repo_root: Path):
    _installed(tmp_path, repo_root, {"test_commands": ["mvn -B test", "pytest"]})
    with pytest.raises(InstallationError, match="several commands"):
        install(target_dir=tmp_path, framework_root=repo_root, force=True)


def test_the_rest_of_the_config_text_stays_as_written():
    text = ("schema_version: 3\n# the human's note\nworkflow:\n  leash: advisory\n  test_commands:\n"
            "    - pytest -q\n  evidence_timeout: 300\n  code_roots: [src/**]\nproject:\n  baseline: draft\n")
    out, notes, errors = rewrite_config_text(text, Path("."))
    assert errors == [] and notes
    assert "# the human's note" in out and "  leash: advisory" in out and "  code_roots: [src/**]" in out
    data = yaml.safe_load(out)
    assert data["workflow"]["tests"]["timeout"] == 300 and data["workflow"]["tests"]["kind"] == "pytest"
    assert "test_commands" not in data["workflow"] and "evidence_timeout" not in data["workflow"]
    assert data["project"] == {"baseline": "draft"}


def test_a_fresh_product_gets_the_templates_of_its_build(tmp_path: Path, repo_root: Path):
    (tmp_path / "pom.xml").write_text("<project/>", encoding="utf-8")
    install(target_dir=tmp_path, framework_root=repo_root)
    data = yaml.safe_load((tmp_path / ".deltafuse" / "config.yaml").read_text(encoding="utf-8"))
    assert data["workflow"]["tests"]["kind"] == "maven"
    assert "-Dsurefire.failIfNoSpecifiedTests=false" in data["workflow"]["tests"]["select"]
