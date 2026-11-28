"""Audit 2026-11, FL-11 and FW-10: gates and `next` run only on the Core the product pins.

FL-11: docs/state-machine.md promised that a product whose config does not match its lock
cannot proceed through gates; the gate command exited 0 - only `validate-layout` compared them.
FW-10: a Core whose identity differs from the lock's pin was refused by `artifact write` alone;
`evidence`, the gate commands and `next` went on recording under another Core's rules. 3.4 П9:
`done` and `next` ask the pin.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from deltafuse.cli import main
from deltafuse.core.decide import apply_decision
from deltafuse.core.fsm import check_gate
from deltafuse.core.lock import product_pin_errors
from deltafuse.core.installer import install
from deltafuse.core.protocol import ProtocolError, done, next_payload
from tests.fixtures.change_builder import MockChangeBuilder


def _config_ahead_of_lock(product: Path) -> None:
    config = product / ".deltafuse" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(\s*version:\s*)\S+", r"\g<1>9.9.9", text, count=1)
    text = re.sub(r"deltafuse://v[0-9.]+", "deltafuse://v9.9.9", text, count=1)
    config.write_text(text, encoding="utf-8")


def _lock_pins_another_hash(product: Path) -> None:
    lock = product / ".deltafuse" / "lock.yaml"
    lock.write_text(
        re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, lock.read_text(encoding="utf-8"), count=1),
        encoding="utf-8",
    )


def _lock_pins_another_version(product: Path) -> None:
    for name in ("lock.yaml", "config.yaml"):
        path = product / ".deltafuse" / name
        text = re.sub(r"(?m)^(\s*version:\s*)\S+", r"\g<1>9.9.9", path.read_text(encoding="utf-8"), count=1)
        path.write_text(re.sub(r"deltafuse://v[0-9.]+", "deltafuse://v9.9.9", text, count=1), encoding="utf-8")


@pytest.mark.parametrize("drift", [_config_ahead_of_lock, _lock_pins_another_hash, _lock_pins_another_version])
def test_a_drifted_pin_stops_gates_done_next_and_evidence(tmp_path: Path, repo_root: Path, drift, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-770", title="Pin").step_through_decompose().step_declare()
    change = builder.change_dir
    assert product_pin_errors(tmp_path) == []
    assert check_gate(change, "declared") == []

    drift(tmp_path)
    assert product_pin_errors(tmp_path)
    assert any("lock" in e for e in check_gate(change, "declared"))
    with pytest.raises(ProtocolError, match="lock"):
        done(change)
    from deltafuse.core.gates import fold

    assert fold(change).held.get("declared") is None  # nothing was recorded

    for target in (tmp_path, change):
        answer = next_payload(target)[0]
        assert answer["requirement"]["owner"] == "human" and answer["halt"]["kind"] == "blocked"
        assert "lock does not match" in answer["instruction"]
    capsys.readouterr()
    assert main(["next", str(tmp_path)]) == 1
    assert main(["done", str(change)]) == 2
    assert main(["evidence", str(change), "--phase", "green", "--task", "TASK-001", "--", "python", "-c", "pass"]) == 2
    assert "lock" in capsys.readouterr().err
    assert not (change / "evidence" / "green" / "TASK-001.yaml").exists()


def test_the_human_can_still_close_a_change_before_upgrading(tmp_path: Path, repo_root: Path):
    """The way out of the upgrade guard stays open: the guard asks for the active Changes to be
    closed, so closing one cannot itself wait for the upgrade."""
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-771", title="Pin").step_intake().step_analyze()
    _lock_pins_another_hash(tmp_path)
    closed = apply_decision(builder.change_dir, status="rejected", close=True, note="closed before the upgrade")
    assert closed["change_status"] == "rejected"


def test_there_is_one_pin_check(tmp_path: Path, repo_root: Path, monkeypatch):
    """3.4 П11: `lock.product_pin_errors` is the one check - the gates (`open.pin` and `open.legacy` ask it once),
    `validate-layout` and the Artifact Writer take its answer; fsm keeps no alias of it."""
    from deltafuse.core import fsm, lock
    from deltafuse.core.gates import Ctx, _open_legacy, _open_pin
    from deltafuse.core.layout import validate_product_layout
    from deltafuse.core.writer import WriterError, write

    install(target_dir=tmp_path, framework_root=repo_root)
    change = MockChangeBuilder(tmp_path, change_id="CHG-772", title="Pin").step_intake().change_dir
    assert not hasattr(fsm, "product_pin_errors")
    asked: list[Path] = []
    legacy = "this product keeps the 3.3 journals (.deltafuse/transitions.jsonl), which DeltaFuse 3.4 does not read"

    def one_check(root):
        asked.append(root)
        return ["the one check", legacy]

    monkeypatch.setattr(lock, "product_pin_errors", one_check)
    ctx = Ctx(change)
    assert _open_pin(ctx).errors == ["the one check"] and _open_legacy(ctx).errors == [legacy]
    assert len(asked) == 1
    assert "the one check" in validate_product_layout(tmp_path)
    with pytest.raises(WriterError, match="the one check"):
        write(change, "request", {"fields": {"claims": [{"kind": "expectation", "text": "x"}]}, "body": "x"})


def test_validate_layout_and_new_ask_the_pin_too(tmp_path: Path, repo_root: Path, capsys):
    """FW-10 re-probe on the merged tree: under a Core the lock does not pin, `validate-layout`
    still answered "is valid" (the finding named it) and `new` opened a Change."""
    install(target_dir=tmp_path, framework_root=repo_root)
    assert main(["validate-layout", str(tmp_path)]) == 0
    assert main(["new", str(tmp_path), "--title", "Before"]) == 0
    _lock_pins_another_version(tmp_path)  # config and lock agree with each other, not with this Core
    capsys.readouterr()
    assert main(["validate-layout", str(tmp_path)]) != 0
    assert "pin" in "".join(capsys.readouterr())
    assert main(["new", str(tmp_path), "--title", "After"]) != 0
    assert "pin" in "".join(capsys.readouterr())
    assert not list((tmp_path / "docs" / "changes").glob("CHG-*-after-*"))
