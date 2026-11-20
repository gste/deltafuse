"""Audit 2026-11-17, at the merge of the lifecycle and leash branches: the rewinds `decide`
really writes are step boundaries for the leash and for `advance` under `leash: enforce`.

The leash branch tested its rewind rule with receipts it wrote itself, by literals copied from
core/transitions.py. Here the human's real commands write them (FL-6, FL-8), every step is
committed through the pre-commit hook, and the Worker's rework passes the leash at `done`.
3.4 П9: the verdicts carry `void_from`; the leash folds the journal as `next` does.
"""

from __future__ import annotations

import sys

from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, ORACLE, cli, commit, git, leash, product_at, put, walk,
)

RUN = [sys.executable, "tests/test_banner.py"]
TASK_FILE = f"docs/changes/{CHANGE}/tasks/TASK-001.md"


def _hooked(root, label: str) -> None:
    proc = commit(root, label, verify=True)
    assert proc.returncode == 0, f"{label}: the hook refused\n{proc.stdout}\n{proc.stderr}"


def _blocked(change) -> None:
    """The Worker's `done --blocked` for TASK-001, as the record it writes. Once `implemented` is
    recorded `done --blocked` itself is refused (it answers a task's Green, section 4.2), so the
    walk writes the record the way the Core does."""
    from tests.fixtures.change_builder import record

    record(change, CHANGE, "done", {"step": "implement", "unit": "TASK-001", "blocked": "the banner oracle is wrong"})


def _clean(root) -> None:
    code, payload = leash(root)
    assert code == 0 and not payload.get("violations"), payload.get("violations") or payload


def _steps(root, dirty: list[str]) -> list[str]:
    from deltafuse.core.leash import collect_chain_envelopes

    return [env["step"] for env in collect_chain_envelopes(root, base="HEAD", dirty=dirty)]


def test_the_leash_reads_the_rewind_marks_from_the_receipt_chain():
    """One source: what `decide` writes (`void_from`), the fold reads and the leash reads are the
    same names (3.4 П9: gates.void_from_of)."""
    from deltafuse.core import gates, leash as leash_mod

    assert not hasattr(leash_mod, "REWIND_TASK_REOPEN") and not hasattr(leash_mod, "SPEC_REJECTED_GAP")
    for void_from, standing in (("declared", "decomposed"), ("specified", "analyzed"), ("analyzed", "intake")):
        row = {"kind": "decide", "act": {"void_from": void_from}}
        assert gates.void_from_of(row) == void_from and leash_mod.rewind_gate(row) == standing
    assert leash_mod.rewind_gate({"kind": "decide", "act": {"verdict": "spec", "status": "accepted"}}) is None


def test_a_task_reopened_after_the_implemented_gate_is_reworked_under_enforce(product_at):
    root, change = product_at("implemented")
    _blocked(change)
    _hooked(root, "the Worker blocks the task")
    cli("decide", change, "--task", "TASK-001", "--status", "reopened", "--note", "the banner is wrong")
    _clean(root)
    _hooked(root, "the human reopens the task")
    assert _steps(root, [TASK_FILE]) == ["declare"]  # the reopen voided `declared` (3.4 П9); not Verify

    # Declare again: the oracle, Red, the gate.
    put(root, "tests/test_banner.py", ORACLE.replace("BANNER", "GREETING").replace("no banner", "no greeting"))
    cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN)
    # 3.4 П9: the reopen voided `declared`; with the Red back the gate holds, and `done` records it.
    from deltafuse.core.gates import Ctx, first_unmet, fold

    assert first_unmet(Ctx(change)) is None
    cli("done", change)
    assert fold(change).last_gate == "declared"
    _clean(root)
    _hooked(root, "declared again")
    # Implement again: the product file the task owns is inside the envelope, not Verify's.
    put(root, "src/app.py", "GREETING = 'hello'\n")
    code, payload = leash(root)
    assert code == 0 and not payload.get("violations"), payload.get("violations") or payload
    for phase in ("green", "regression"):
        cli("evidence", change, "--phase", phase, "--task", "TASK-001", "--", *RUN)
    # The step's writes are inside the Implement envelope, and the gate holds again.
    _clean(root)
    assert first_unmet(Ctx(change)) is None
    cli("done", change)
    assert fold(change).last_gate == "implemented"
    _hooked(root, "implemented again")


def test_a_write_outside_the_reopened_task_is_still_refused(product_at):
    """The bypass: the rewind opens the reopened task's step, not the product."""
    root, change = product_at("implemented")
    _blocked(change)
    commit(root, "blocked")
    cli("decide", change, "--task", "TASK-001", "--status", "reopened")
    commit(root, "reopened")
    put(root, "src/other.py", "Y = 2\n")
    code, payload = leash(root)
    assert code != 0 and any("src/other.py" in v for v in payload["violations"]), payload
    proc = commit(root, "outside the task", verify=True)
    assert proc.returncode != 0


def test_a_rejected_accepted_specification_is_specified_again_under_enforce(product_at):
    root, change = product_at("implemented")
    cli("decide", change, "--spec", "--status", "rejected")
    _clean(root)
    _hooked(root, "the human rejects the accepted specification")

    spec = root / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("print a banner", "print a greeting banner"),
                    encoding="utf-8")
    _clean(root)  # Specify writes the specification again; under Verify's envelope it was a violation
    cli("done", change)  # 3.4 П9: the slice's Specify is done again (the rejection voided its bit)
    _hooked(root, "specify again")
    code, out = cli("decide", change, "--spec", "--status", "accepted", check=False)
    assert code == 0, out
    _clean(root)
    _hooked(root, "accepted again")
    # The Worker's done in Decompose: decomposed and declared hold on what is on disk.
    cli("done", change)
    _clean(root)
    _hooked(root, "decomposed and declared again")
    # Implement again.
    put(root, "src/app.py", "BANNER = 'hello, greeting'\n")
    _clean(root)
    for phase in ("green", "regression"):
        cli("evidence", change, "--phase", phase, "--task", "TASK-001", "--", *RUN)
    code, out = cli("done", change, check=False)
    assert code == 0, out
    from deltafuse.core.gates import fold

    assert fold(change).last_gate == "implemented"
    _hooked(root, "implemented again")


def test_product_code_written_while_the_specification_is_rejected_is_refused(product_at):
    """The bypass: after the rejection the step is Specify, so the Implement envelope is closed."""
    root, change = product_at("implemented")
    cli("decide", change, "--spec", "--status", "rejected")
    commit(root, "rejected")
    put(root, "src/app.py", "BANNER = 'again'\n")
    code, payload = leash(root)
    assert code != 0 and any("src/app.py" in v for v in payload["violations"]), payload


def test_a_rejection_not_committed_before_the_next_step_is_no_dead_end(product_at):
    """Re-probe 2026-11-17: mid-Implement, Green and regression committed, the human rejects the
    accepted specification and nothing is committed before Specify proposes again. Re-acceptance
    was refused at the leash - the records `decide` had archived read as the Worker's deletions -
    and no later commit or verdict got out; only closing the Change did."""
    root, change = product_at("declared")
    put(root, "src/app.py", "BANNER = 'hello'\n")
    for phase in ("green", "regression"):
        cli("evidence", change, "--phase", phase, "--task", "TASK-001", "--", *RUN)
    _hooked(root, "green and regression recorded")
    # Recorded again and not committed: what `decide` archives is not what the last commit holds.
    cli("evidence", change, "--phase", "green", "--task", "TASK-001", "--", *RUN)
    cli("decide", change, "--spec", "--status", "rejected")
    cli("done", change)  # the slice specified again (3.4 П9)
    _clean(root)
    code, out = cli("decide", change, "--spec", "--status", "accepted", check=False)
    assert code == 0, out
    _hooked(root, "rejected, proposed and accepted again in one commit")
