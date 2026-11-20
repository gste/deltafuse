import sys
import yaml
import json
from pathlib import Path
from deltafuse.cli import main
from deltafuse.core.installer import install

def test_cli_explain_replaces_check_gate(tmp_path: Path, repo_root: Path, monkeypatch, capsys):
    """3.4 П9: `check-gate` is gone; `next <change> --explain` answers every gate's requirements, read only."""
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    assert main(['next', str(tmp_path / 'docs' / 'changes' / 'CHG-001'), '--explain']) == 2  # not a Change
    capsys.readouterr()
    builder = MockChangeBuilder(tmp_path, change_id='CHG-001').step_intake()
    before = (builder.change_dir / 'receipts.jsonl').is_file()
    assert main(['next', str(builder.change_dir), '--explain']) == 0
    out, _ = capsys.readouterr()
    assert 'gate intake: current' in out and 'missing intake.done (worker)' in out
    assert (builder.change_dir / 'receipts.jsonl').is_file() == before  # nothing written
    assert main(['next', str(builder.change_dir), '--explain', '--json']) == 0
    data = json.loads(capsys.readouterr()[0])
    assert [g['gate'] for g in data['gates']][0] == 'intake' and data['gates'][0]['current']


def test_cli_validate_layout(tmp_path: Path, repo_root: Path, capsys):
    # fuseback handoff checks the product it hands over with this command.
    install(target_dir=tmp_path, framework_root=repo_root)
    assert main(['validate-layout', str(tmp_path)]) == 0
    out, _ = capsys.readouterr()
    assert "DeltaFuse product layout at" in out and "is valid." in out


def test_cli_init_checks_the_layout_it_installed(tmp_path: Path, monkeypatch, capsys):
    assert main(['init', str(tmp_path / "ok"), '--agents-md', 'bridge']) == 0
    capsys.readouterr()

    import deltafuse.cli as cli
    monkeypatch.setattr(cli, "validate_product_layout", lambda root: ["adapter skill 'run' is stale"])
    assert main(['init', str(tmp_path / "broken"), '--agents-md', 'bridge']) == 1
    _, err = capsys.readouterr()
    assert "product layout" in err and "adapter skill 'run' is stale" in err


def test_cli_evidence_red_already_green(tmp_path: Path, repo_root: Path, capsys):
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-027", title="CLI evidence").step_through_decompose()
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_task-001.py").write_text("assert True\n", encoding="utf-8")
    ret = main(
        [
            "evidence",
            str(builder.change_dir),
            "--phase",
            "red",
            "--task",
            "TASK-001",
            "--changed-path",
            "tests/test_task-001.py",
            "--",
            sys.executable,
            "tests/test_task-001.py",
        ]
    )
    out, err = capsys.readouterr()
    assert ret == 0, err
    assert "Evidence is authentic" in out
    red = yaml.safe_load(
        (builder.change_dir / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8")
    )
    assert red["result"] == "already-green"


def test_cli_evidence_requires_command(tmp_path: Path, repo_root: Path, capsys):
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-028").step_intake()
    ret = main(
        [
            "evidence",
            str(builder.change_dir),
            "--phase",
            "red",
            "--task",
            "TASK-001",
        ]
    )
    _, err = capsys.readouterr()
    assert ret == 2
    # 3.4 П3: without a command the Core builds one from `workflow.tests`, which this product lacks.
    assert "workflow.tests" in err and "nothing was run" in err
