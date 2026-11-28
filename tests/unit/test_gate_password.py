"""Optional Human Gate password (roadmap item 4, 2026-09-22)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deltafuse.cli import main
from deltafuse.core import gate_password, receipts


def _verdicts(root):
    return [r for r in receipts.product_records(root) if r["kind"] == "decide"]
from deltafuse.core.decide import DecideError, apply_decision
from deltafuse.core.installer import install
from deltafuse.core.leash import check_paths

PASSWORD = "correct horse"


@pytest.fixture(autouse=True)
def _fast_kdf(monkeypatch):
    monkeypatch.setattr(gate_password, "ITERATIONS", 1_000)


def _product(tmp_path: Path, repo_root: Path) -> Path:
    install(target_dir=tmp_path, framework_root=repo_root)
    decisions = tmp_path / "docs" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    (decisions / "DEC-0009.md").write_text(
        "---\n"
        "id: DEC-0009\n"
        "title: Storage\n"
        "kind: architecture\n"
        "status: proposed\n"
        "owner: human\n"
        "change: null\n"
        "affects: {capabilities: [system.core], spec_refs: []}\n"
        "---\n# Decision\n",
        encoding="utf-8",
    )
    return tmp_path


def _decision(root: Path) -> Path:
    return root / "docs" / "decisions" / "DEC-0009.md"


def test_file_holds_a_salted_hash_not_the_password(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    assert not gate_password.is_enabled(root)

    gate_password.set_password(root, PASSWORD)

    stored = gate_password.password_path(root).read_text(encoding="utf-8")
    assert PASSWORD not in stored and "salt" in stored
    assert gate_password.verify_password(root, PASSWORD)
    assert not gate_password.verify_password(root, "wrong password")
    assert not gate_password.verify_password(root, None)


def test_change_and_clear_need_the_current_password(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)

    with pytest.raises(gate_password.GatePasswordError, match="current"):
        gate_password.set_password(root, "another password")
    with pytest.raises(gate_password.GatePasswordError, match="current"):
        gate_password.clear_password(root, "wrong password")
    with pytest.raises(gate_password.GatePasswordError, match="at least"):
        gate_password.set_password(root, "short", current=PASSWORD)

    gate_password.clear_password(root, PASSWORD)
    assert not gate_password.is_enabled(root)


def test_decide_without_password_records_none(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)

    result = apply_decision(root, status="accepted", decision="DEC-0009", note="the answer")

    assert result["human_check"] == "none"
    assert _verdicts(root)[-1]["human_check"] == "none"


@pytest.mark.parametrize("prompt", [None, lambda: "wrong password"])
def test_decide_refused_before_any_write(tmp_path: Path, repo_root: Path, prompt):
    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)
    before = _decision(root).read_bytes()

    with pytest.raises(DecideError, match="password"):
        apply_decision(root, status="accepted", decision="DEC-0009", password_prompt=prompt, note="the answer")

    assert _decision(root).read_bytes() == before
    assert _verdicts(root) == []


def test_decide_with_password_records_the_check(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)

    result = apply_decision(
        root, status="accepted", decision="DEC-0009", password_prompt=lambda: PASSWORD, note="the answer"
    )

    assert result["ok"] and result["human_check"] == "password"
    receipt = _verdicts(root)[-1]
    assert receipt["human_check"] == "password" and receipt["by"] == "human"


def test_failed_receipt_undoes_the_verdict(tmp_path: Path, repo_root: Path, monkeypatch):
    root = _product(tmp_path, repo_root)
    before = _decision(root).read_bytes()

    def broken(*_args, **_kwargs):
        raise receipts.ReceiptError("disk full")

    monkeypatch.setattr(receipts, "write_product_record", broken)
    with pytest.raises(DecideError, match="not recorded"):
        apply_decision(root, status="accepted", decision="DEC-0009", note="the answer")

    assert _decision(root).read_bytes() == before


def test_cli_refuses_without_a_terminal(tmp_path: Path, repo_root: Path, monkeypatch, capsys):
    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)

    code = main(["decide", str(root), "--decision", "DEC-0009", "--status", "accepted", "--note", "the answer"])

    assert code == 1
    assert "interactive terminal" in capsys.readouterr().err
    assert "status: proposed" in _decision(root).read_text(encoding="utf-8")


def test_cli_status_reports_enabled(tmp_path: Path, repo_root: Path, capsys):
    root = _product(tmp_path, repo_root)
    assert main(["gate-password", "status", str(root)]) == 0
    assert "disabled" in capsys.readouterr().out
    gate_password.set_password(root, PASSWORD)
    assert main(["gate-password", "status", str(root)]) == 0
    assert "enabled" in capsys.readouterr().out


def test_leash_refuses_the_password_file_in_a_worker_diff(tmp_path: Path):
    errors = check_paths([gate_password.PASSWORD_REL], product_root=tmp_path, base=None, head=None)
    assert errors and "Core-owned" in errors[0]


def test_journal_json_carries_no_secret(tmp_path: Path, repo_root: Path):
    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)
    apply_decision(root, status="accepted", decision="DEC-0009", password_prompt=lambda: PASSWORD, note="the answer")
    [path] = [p for p in sorted((root / receipts.PRODUCT_DIR).glob("*.json"))
              if json.loads(p.read_text(encoding="utf-8"))["kind"] == "decide"]
    journal = path.read_text(encoding="utf-8")
    assert PASSWORD not in journal
    assert json.loads(journal)


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="the NUL device is a Windows console look-alike")
def test_cli_refuses_stdin_from_nul_instead_of_hanging(tmp_path: Path, repo_root: Path):
    """df-gates #9: on Windows `isatty()` is True for stdin redirected from NUL - what an agent's
    shell often gives a command - so `decide` passed the terminal check and blocked in getpass,
    which reads the console, for ever. Only a real console counts as a terminal."""
    import os
    import subprocess
    import sys

    root = _product(tmp_path, repo_root)
    gate_password.set_password(root, PASSWORD)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(repo_root / "src"), str(repo_root)]))
    with open(os.devnull, "rb") as nul:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "deltafuse", "decide", str(root), "--decision", "DEC-0009",
                 "--status", "accepted", "--note", "the answer"],
                stdin=nul, capture_output=True, text=True, env=env, timeout=60,
            )
        except subprocess.TimeoutExpired:
            pytest.fail("decide with stdin from NUL waited for a password instead of refusing")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "interactive terminal" in proc.stderr
    assert "status: proposed" in _decision(root).read_text(encoding="utf-8")
