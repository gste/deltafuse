"""Audit 2026-11-17 (df-leash side of two df-lifecycle changes).

FW-10: the pre-commit hook and `deltafuse leash` judge only on the Core the product pins, with a
config that matches the lock (df-lifecycle made the gates, `state`, `evidence` and `next` ask the
same; the check lives in core/lock.py so both read one answer).

Rewinds: the records with which the Core takes a Change back are step boundaries for the leash -
a reopened gap (to Analyze), a rejected accepted specification (`decide` with rewind
`spec-rejected`, to `analyzed`; FL-6) and a task reopened after the `implemented` gate
(`decide` with rewind `task-reopen`, to `declared`; FL-8).
"""

from __future__ import annotations

import re

import pytest

from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, cli, commit, git, leash, product_at, put, walk,
)


# --- FW-10 ------------------------------------------------------------------------------

def _another_core(root) -> None:
    lock = root / ".deltafuse" / "lock.yaml"
    lock.write_text(re.sub(r"sha256:[0-9a-f]{64}", "sha256:" + "ab" * 32, lock.read_text(encoding="utf-8")),
                    encoding="utf-8")


def _config_ahead_of_lock(root) -> None:
    config = root / ".deltafuse" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(\s*version:\s*)\S+", r"\g<1>9.9.9", text, count=1)
    text = re.sub(r"deltafuse://v[0-9.]+", "deltafuse://v9.9.9", text, count=1)
    config.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("break_pin", [_another_core, _config_ahead_of_lock])
def test_the_leash_refuses_on_a_core_the_product_does_not_pin(product_at, break_pin):
    root, _ = product_at("declared")
    code, out = cli("leash", root, check=False)
    assert code == 0, out
    break_pin(root)
    code, out = cli("leash", root, check=False)
    assert code == 2 and "pin" in out, out


@pytest.mark.parametrize("break_pin", [_another_core, _config_ahead_of_lock])
def test_the_hook_and_the_other_leash_modes_refuse_too(product_at, break_pin):
    """The twins: the hook (the index), `--file`, and CI's `--base/--head`."""
    root, _ = product_at("declared")
    base = git(root, "rev-parse", "HEAD").stdout.strip()
    break_pin(root)
    proc = commit(root, "judged by another Core", verify=True)
    assert proc.returncode != 0 and "pin" in proc.stdout + proc.stderr, proc.stdout + proc.stderr
    code, out = cli("leash", root, "--file", "src/app.py", check=False)
    assert code == 2 and "pin" in out, out
    code, out = cli("leash", root, "--base", base, "--head", "HEAD", check=False)
    assert code == 2 and "pin" in out, out


def test_the_pin_check_is_the_one_in_lock(product_at):
    from deltafuse.core.lock import product_pin_errors

    root, _ = product_at("declared")
    assert product_pin_errors(root) == []
    _another_core(root)
    assert product_pin_errors(root)
    assert product_pin_errors(root.parent) == []  # no lock: not a product, not judged here


# --- rewind receipts --------------------------------------------------------------------

def _rewind(root, **act) -> None:
    from tests.fixtures.change_builder import record

    record(root / "docs" / "changes" / CHANGE, CHANGE, "decide", act, by="human")


TASK_REOPEN = {"subject": "task:TASK-001", "decision": "returned", "to": "declare", "task": "TASK-001", "void_from": "declared"}
SPEC_REJECTED = {"subject": "spec", "decision": "returned", "to": "specify", "void_from": "specified"}
GAP = {"subject": "routing", "decision": "returned", "to": "analyze", "gap": "spec-gap", "void_from": "analyzed"}


# 3.4 П9: a rewind voids the gates from its own on (void_from); the last gate left standing is
# the one before it - a reopened task is declared again, so `decomposed` stands.
@pytest.mark.parametrize("entry,gate", [(TASK_REOPEN, "decomposed"), (SPEC_REJECTED, "analyzed"), (GAP, "intake")])
def test_a_rewind_receipt_sets_the_last_gate(entry, gate):
    """3.4 П2: the leash keeps no chain of steps; the fold (core/gates.py) says where a rewind leaves a
    Change, and the phases judge from the rewind on (writeset.step_boundary)."""
    from deltafuse.core.gates import fold_rows

    def last_gate(rows):
        return fold_rows(rows, CHANGE).last_gate

    passed = ("intake", "analyzed", "specified", "decomposed", "declared", "implemented")
    rows = [{"kind": "gate", "change": CHANGE, "act": {"gate": g}} for g in passed]
    rows.append({"kind": "decide", "change": CHANGE, "act": entry})
    assert last_gate(rows) == gate
    # a verdict that voids nothing (a Decision's) is not a rewind
    rows.append({"kind": "decide", "change": CHANGE, "act": {"subject": "decision:DEC-0001", "decision": "accepted"}})
    assert last_gate(rows) == gate
