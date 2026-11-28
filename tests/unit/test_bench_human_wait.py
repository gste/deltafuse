"""A gate that only waits for the human is not the model's retry.

M01 on `qwen/qwen3.8-27b` (2026-09-22): of its three gate refusals, two were
`specified` waiting for `deltafuse decide`. The Worker cannot act on those -
the skills tell it to stop and report - yet they were charged to T3 and to the
process score. 3.4 П9: `done` says whose the requirement it stopped at is (`owner`); the
bench reads that, not the error texts.
"""

from __future__ import annotations

from deltafuse.bench.journal import summarize_journal, waits_for_human

WAIT = {
    "cmd": "done",
    "gate": "specified",
    "ok": False,
    "requirement": "specified.verdict",
    "owner": "human",
    "errors": [],
    "n_errors": 0,
}
OWN_FAULT = {
    "cmd": "done",
    "gate": "declared",
    "ok": False,
    "requirement": "declared.red",
    "owner": "worker",
    "errors": ["task TASK-001 cannot be declared: its Red record is not authentic"],
    "n_errors": 1,
}


def test_only_the_humans_requirement_counts_as_waiting():
    assert waits_for_human(WAIT) is True
    assert waits_for_human(OWN_FAULT) is False
    assert waits_for_human({**WAIT, "ok": True}) is False
    # Another command's refusal is never a wait, whatever its text says.
    assert waits_for_human({**WAIT, "cmd": "evidence"}) is False


def test_waiting_is_neither_an_attempt_nor_a_retry():
    summary = summarize_journal([WAIT, OWN_FAULT, {"cmd": "done", "gate": "declared", "ok": True}])
    assert summary["gate_attempts"] == 2
    assert summary["gate_retries"] == 1
    assert summary["human_waits"] == 1
    assert "specified" not in summary["check_gate"]


def test_a_run_that_only_waited_has_no_retries():
    summary = summarize_journal([WAIT, WAIT, {"cmd": "done", "gate": "specified", "ok": True}])
    assert summary["gate_retries"] == 0 and summary["human_waits"] == 2


def test_a_refused_done_is_a_gate_retry():
    """Bench T3 reads gate retries from the command that records a gate - `done` (3.4 П9)."""
    fail = {**OWN_FAULT, "seq": 1}
    ok = {"cmd": "done", "gate": "declared", "ok": True, "seq": 2}
    summary = summarize_journal([fail, ok])
    assert summary["gate_retries"] == 1
    assert summary["by_stage"]["declare"] == {"attempts": 2, "retries": 1}
    (cycle,) = summary["cycles"]
    assert cycle["gate"] == "declared" and cycle["n"] == 2 and cycle["fail"] == 1 and cycle["ok"]


def test_the_cli_journals_a_refused_done_with_its_owner_and_one_error_per_finding(tmp_path, repo_root):
    from deltafuse.bench.journal import load_events
    from deltafuse.cli import main
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    (tmp_path / ".deltafuse" / "bench.yaml").write_text("case: J\n", encoding="utf-8")  # a bench product journals
    builder = MockChangeBuilder(tmp_path, change_id="CHG-501", title="Journal").step_intake()
    (builder.change_dir / "request.md").unlink()
    assert main(["done", str(builder.change_dir)]) == 1
    (event,) = [e for e in load_events(tmp_path) if e.get("cmd") == "done"]
    assert event["ok"] is False and event["owner"] == "worker" and event["requirement"] == "open.package"
    assert event["n_errors"] == len(event["errors"]) >= 1
    assert not waits_for_human(event)
