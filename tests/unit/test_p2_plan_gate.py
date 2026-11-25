"""3.4 П2, step 7: the `plan` Human Gate (М7) and `decide --plan` (owner's decision 6)."""

from __future__ import annotations

import json

from deltafuse.core import gates, receipts
from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, TASK_FIELDS, cli, commit, product_at, set_workflow, walk, write,
)


def _with_plan_gate(product_at, stage: str = "specified"):
    root, change = product_at(stage)
    set_workflow(root, human_gates=["spec", "plan"])
    commit(root, "the human: a plan gate")  # the human's setting, read as committed
    return root, change


def _next(root) -> dict:
    code, out = cli("next", root, "--json", check=False)
    return json.loads(out[out.index("{"):out.rindex("}") + 1])


def _decompose(root, change) -> None:
    write(root, "task", {"identity": "TASK-001", "fields": TASK_FIELDS, "body": "Print the banner."})
    cli("done", change, check=False)


def test_without_the_key_decompose_records_its_gate(product_at):
    root, change = product_at("specified")
    _decompose(root, change)
    assert "decomposed" in gates.fold(change).held


def test_the_plan_halt_shows_the_write_set(product_at):
    root, change = _with_plan_gate(product_at)
    _decompose(root, change)
    assert "decomposed" not in gates.fold(change).held
    data = _next(root)
    assert data["requirement"]["id"] == "decomposed.plan" and data["halt"]["kind"] == "plan", data
    assert "src/app.py" in data["instruction"] and "tests/test_banner.py" in data["instruction"], data
    ids = {c["id"] for c in data["halt"]["choices"]}
    assert {f"accept-plan:{CHANGE}", "return-decompose"} <= ids, ids


def test_accept_records_the_gate_on_the_digest_of_the_set(product_at):
    root, change = _with_plan_gate(product_at)
    _decompose(root, change)
    code, out = cli("decide", change, "--plan", "--status", "accepted", "--note", "fine", "--json", check=False)
    assert code == 0, out
    state = gates.fold(change)
    record = state.held["decomposed"]
    verdict = [r for r in receipts.records(change) if (r.get("act") or {}).get("subject") == "plan"][-1]
    assert verdict["act"]["write_set_digest"] == record["act"]["write_set"]["digest"]
    assert record["by"] == "human"


def test_a_set_changed_after_the_verdict_is_not_the_one_accepted(product_at):
    root, change = _with_plan_gate(product_at)
    _decompose(root, change)
    receipts.append(change, change=CHANGE, kind="decide", by="human",
                    act={"subject": "plan", "decision": "accepted", "write_set_digest": "sha256:other"})
    answer = gates.first_unmet(gates.Ctx(change))
    assert answer.id == "decomposed.plan" and "changed after" in answer.outcome.instruction, answer


def test_reject_with_a_note_sends_decompose_back_and_the_writer_takes_tasks_again(product_at):
    root, change = _with_plan_gate(product_at)
    _decompose(root, change)
    code, out = cli("return", change, "--to", "decompose", "--note", "split the banner task",
                    check=False)
    assert code == 0, out
    state = gates.fold(change)
    assert state.bit("decompose") is None and "decomposed" not in state.held
    data = _next(root)
    # 3.4 П5: the same plan as the human returned is refused (`decomposed.changed`), the reason in the instruction.
    assert data["requirement"]["id"] == "decomposed.changed" and "split the banner task" in data["instruction"], data
    code, out = write(root, "task", {"identity": "TASK-002", "fields": {**TASK_FIELDS, "title": "Second",
                                                                       "allowed_paths": ["src/second.py"]},
                                     "body": "b"}, check=False)
    assert code == 0, out  # Decompose is open again
    assert _next(root)["requirement"]["id"] == "decomposed.done"
    cli("done", change, check=False)
    assert _next(root)["requirement"]["id"] == "decomposed.plan"
    cli("decide", change, "--plan", "--status", "accepted")
    assert "decomposed" in gates.fold(change).held


def test_reject_without_the_plan_gate_returns_a_change_past_decompose(product_at):
    """B-8's way back to Decompose, before П5's `return --to decompose`."""
    root, change = product_at("declared")
    code, out = cli("return", change, "--to", "decompose", "--note", "the tasks miss a case",
                    check=False)
    assert code == 0, out
    state = gates.fold(change)
    assert "decomposed" not in state.held and "declared" not in state.held and "specified" in state.held
    code, out = cli("decide", change, "--plan", "--status", "rejected", check=False)
    assert code == 1 and "deltafuse return" in out  # 3.4 П5: a rejection is the return
    code, out = cli("decide", change, "--plan", "--status", "accepted", check=False)
    assert code == 1 and "no plan" in out


def test_human_gates_is_the_humans_setting(tmp_path):
    from deltafuse.core.config import HUMAN_WORKFLOW_KEYS, load_human_gates, validate_config

    assert "human_gates" in HUMAN_WORKFLOW_KEYS
    (tmp_path / ".deltafuse").mkdir()
    cfg = tmp_path / ".deltafuse" / "config.yaml"
    for value, ok in ((["spec", "plan"], True), (["spec"], True), (["plan"], False), (["spec", "result"], False)):
        cfg.write_text(f"schema_version: 3\nworkflow:\n  human_gates: {json.dumps(value)}\n", encoding="utf-8")
        named = [e for e in validate_config(tmp_path) if "human_gates" in e]
        assert (named == []) is ok, (value, named)
    cfg.write_text("schema_version: 3\nworkflow: {}\n", encoding="utf-8")
    assert load_human_gates(tmp_path) == ("spec",)
