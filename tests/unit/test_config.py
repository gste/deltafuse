"""DF3-009 item 5: unified config validator."""

from __future__ import annotations

from pathlib import Path

from deltafuse.core.config import validate_config
from deltafuse.core.installer import install


def test_fresh_install_config_is_valid(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    assert validate_config(tmp_path) == []


def test_unknown_and_out_of_range_values_fail(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    config.write_text(
        "schema_version: 3\n"
        "project:\n"
        "  baseline: maybe\n"          # invalid baseline
        "  typo_key: 1\n"              # unknown project key
        "workflow:\n"
        "  leash: sideways\n"          # invalid mode
        "  integrity_profile: seal\n"  # unknown profile
        "  code_roots: [src]\n"        # not a glob
        "  evidence_timeout: soon\n"   # not seconds
        "  test_commands: [\"pytest\"]\n",
        encoding="utf-8",
    )
    errors = validate_config(tmp_path)
    text = " ".join(errors)
    assert "baseline" in text and "unknown project keys" in text
    assert "leash" in text and "integrity_profile" in text and "code_roots" in text
    assert "evidence_timeout" in text


def test_legacy_schema_version_fails_closed(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    config.write_text("schema_version: 2\n", encoding="utf-8")
    errors = validate_config(tmp_path)
    assert errors and "v3" in errors[0]


def test_trace_claims_accepts_off_and_warn_rejects_anything_else(tmp_path: Path, repo_root: Path):
    """P12: workflow.trace_claims is off (default) or warn - never a gate error, so it is
    validated the same way as workflow.leash."""
    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    for mode, ok in (("off", True), ('"off"', True), ("warn", True), ("enforce", False)):
        config.write_text(f"schema_version: 3\nworkflow:\n  trace_claims: {mode}\n", encoding="utf-8")
        errors = validate_config(tmp_path)
        assert (errors == []) == ok, (mode, errors)


def test_validate_config_json_exits_1_on_errors_and_prints_only_json(tmp_path, repo_root, capsys):
    """Codebase audit 2026-10-21: `validate-config --json` printed the JSON, then the "valid"
    line, and exited 0 whatever the errors were."""
    import json

    from deltafuse.cli import main
    from deltafuse.core.installer import install

    install(target_dir=tmp_path, framework_root=repo_root)
    config = tmp_path / ".deltafuse" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "no_such_key: 1\n", encoding="utf-8")
    assert main(["validate-config", str(tmp_path), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["errors"]



def test_the_dead_keys_are_unknown_keys(tmp_path, repo_root):
    """3.4 П11: `paths`, `workflow.auto_accept_decisions`, `integrity_profile`, `call_width`, `schema_version` and
    `project.capability_catalog` - nothing read them; `init --force` takes them out, and a config that has them
    is refused as one with a typo."""
    install(target_dir=tmp_path, framework_root=repo_root)
    assert validate_config(tmp_path) == []
    config = tmp_path / ".deltafuse" / "config.yaml"
    config.write_text(
        "schema_version: 3\n"
        "paths:\n  changes: docs/changes\n"
        "workflow:\n  schema_version: 3\n  auto_accept_decisions: false\n  integrity_profile: local\n"
        "  call_width: narrow\n"
        "project:\n  capability_catalog: docs/spec/_capabilities.yaml\n",
        encoding="utf-8",
    )
    errors = validate_config(tmp_path)
    assert "config.yaml: unknown top-level keys ['paths']" in errors, errors
    assert ("config.yaml: unknown workflow keys ['auto_accept_decisions', 'call_width', 'integrity_profile', "
            "'schema_version']") in errors, errors
    assert "config.yaml: unknown project keys ['capability_catalog']" in errors, errors
