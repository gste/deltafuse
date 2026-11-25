from pathlib import Path

import yaml

from deltafuse.cli import main
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.installer import install
from deltafuse.core.protocol import exit_code, next_payload
from tests.fixtures.change_builder import MockChangeBuilder


def _set_slice_status(change_dir: Path, slice_id: str, status: str) -> None:
    slice_file = change_dir / "slices" / f"{slice_id}.md"
    meta, body = parse_frontmatter(slice_file.read_text(encoding="utf-8"))
    if status is None:
        meta.pop("status", None)
    else:
        meta["status"] = status
    slice_file.write_text(
        f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n{body}",
        encoding="utf-8",
    )


def _specify_answer(change_dir: Path):
    """The first unmet requirement of the `specified` gate (3.4 П9: a slice's pass is its bit)."""
    from deltafuse.core.gates import Ctx, first_unmet

    return first_unmet(Ctx(change_dir), "specified")


def _specified(builder: MockChangeBuilder, slice_id: str) -> None:
    """The slice's `done` record: the Specify bit."""
    builder.done_bit("specify", slice_id)


def test_next_specify_pass_names_first_slice(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-070", title="Specify first slice")
        .step_intake()
        .step_analyze()
    )
    builder._core_advance("analyzed")
    answer = _specify_answer(builder.change_dir)
    assert answer is not None
    assert answer.id == "specified.slice"
    assert answer.outcome.unit == "system.core"
    assert "system.core" in answer.outcome.instruction
    assert "docs/spec/core.md" in answer.outcome.read
    assert "docs/spec/core.md" in answer.outcome.write
    assert "docs/spec/**" not in answer.outcome.read
    assert "docs/spec/**" not in answer.outcome.write
    assert "docs/spec/_capabilities.yaml" in answer.outcome.write


def test_next_specify_pass_second_slice_then_close(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = (
        MockChangeBuilder(tmp_path, change_id="CHG-071", title="Specify two slices")
        .step_intake(claims=["CR-001", "CR-002"])
        .step_analyze(slices=["system.core", "system.extra"])
    )
    builder._core_advance("analyzed")
    answer = _specify_answer(builder.change_dir)
    assert (answer.id, answer.outcome.unit) == ("specified.slice", "system.core")

    _specified(builder, "system.core")
    answer = _specify_answer(builder.change_dir)
    assert (answer.id, answer.outcome.unit) == ("specified.slice", "system.extra")

    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nNew.\n", encoding="utf-8")
    _specified(builder, "system.extra")
    answer = _specify_answer(builder.change_dir)
    # Every slice specified, a requirement changed: what is left is the delta's own checks (no spec-delta.md
    # yet here; 3.4 П4).
    assert answer.id == "specified.delta" and answer.outcome.unit is None
    assert "docs/spec/**" not in (answer.outcome.read or [])
    assert "docs/spec/**" not in (answer.outcome.write or [])


def _analyzed(tmp_path: Path, repo_root: Path, change_id: str, title: str) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title=title).step_intake().step_analyze()
    builder._core_advance("analyzed")
    return builder


def test_next_after_analyze_selects_specify_slice(tmp_path: Path, repo_root: Path):
    builder = _analyzed(tmp_path, repo_root, "CHG-072", "Queue specify")
    data, code = next_payload(tmp_path)
    assert exit_code(data) == 0
    assert data["skill"] == "specify"
    assert data["requirement"] == {"id": "specified.slice", "owner": "worker", "unit": "system.core"}
    assert "system.core" in data["instruction"] and "docs/spec/core.md" in data["instruction"]
    assert "docs/spec/core.md" in data["read"]
    assert "docs/spec/**" not in data["read"]
    assert data["path"] == builder.change_dir.relative_to(tmp_path).as_posix()


def test_next_specify_json_omits_spec_tree(tmp_path: Path, repo_root: Path, capsys):
    import json

    builder = _analyzed(tmp_path, repo_root, "CHG-073", "Specify json")
    before = (builder.change_dir / "change.yaml").read_text(encoding="utf-8")
    ret = main(["next", str(builder.change_dir), "--json"])
    out, _ = capsys.readouterr()
    assert ret == 0
    data = json.loads(out)
    assert data["skill"] == "specify"
    assert data["requirement"]["id"] == "specified.slice" and data["requirement"]["unit"] == "system.core"
    assert "docs/spec/**" not in data["read"]
    assert "docs/spec/core.md" in data["read"]
    assert "docs/spec/**" not in data["write"]
    assert "docs/spec/core.md" in data["write"]
    assert (builder.change_dir / "change.yaml").read_text(encoding="utf-8") == before


def test_next_specify_close_when_slices_specified(tmp_path: Path, repo_root: Path):
    """Every slice's Specify recorded (its `done` bit - a status set by hand in the slice file is no
    bit), and no spec delta: the machine checks name it."""
    builder = _analyzed(tmp_path, repo_root, "CHG-074", "Specify close")
    slice_file = builder.change_dir / "slices" / "system.core.md"
    written = slice_file.read_bytes()
    _set_slice_status(builder.change_dir, "system.core", "specified")
    data, _ = next_payload(tmp_path)
    # 3.4 П9: a slice holds no status; one set by hand records nothing. 3.4 П10: a hand edit of a slice
    # past Analyze, the human's to undo.
    assert data["requirement"]["id"] == "open.package"
    assert "system.core.md was written by hand" in data["instruction"], data
    slice_file.write_bytes(written)  # the human restores the file the Writer wrote
    data, _ = next_payload(tmp_path)
    assert data["requirement"]["id"] == "specified.slice"
    # 3.4 П4: a slice that changed a requirement says what and why in spec-delta.md.
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nNew.\n", encoding="utf-8")
    builder.done_bit("specify", "system.core")
    data, _ = next_payload(tmp_path)
    assert data["skill"] == "specify"
    assert data["requirement"]["id"] == "specified.delta"
    assert any("spec-delta.md is missing" in e for e in data["errors"])


def test_next_human_specify_slice_skips_specified_gate(tmp_path: Path, repo_root: Path, capsys):
    builder = _analyzed(tmp_path, repo_root, "CHG-075", "Human specify")
    ret = main(["next", str(builder.change_dir), "--human"])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert "requirement: specified.slice (worker) unit system.core" in out
    assert "advance" not in out and "deltafuse done" in out
    assert "read: docs/spec/**" not in out
    assert "docs/spec/core.md" in out
