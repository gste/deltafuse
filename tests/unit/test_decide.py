"""Human Gate apply: decide records a click, next does not auto-accept."""

from __future__ import annotations

from pathlib import Path

from deltafuse.cli import main
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.installer import install
from deltafuse.core.protocol import next_payload
from tests.fixtures.change_builder import MockChangeBuilder
from tests.unit.test_queue import _write_proposed_dec


def test_decide_accepts_decision_and_unblocks(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-071", title="Decide").step_intake()
    # Real flow: a Change reaches blocked-on-decision only after the intake gate.
    builder._core_advance("intake")
    dec = _write_proposed_dec(tmp_path, "CHG-071")
    rel = str(builder.change_dir)
    ret = main(["decide", rel, "--decision", "DEC-0001", "--status", "accepted", "--note", "the answer"])
    out, _ = capsys.readouterr()
    assert ret == 0
    assert "accepted" in out
    meta, _ = parse_frontmatter(dec.read_text(encoding="utf-8"))
    assert meta["status"] == "accepted"
    selected = next_payload(tmp_path)[0]
    assert selected["halt"] is None and selected["skill"] == "analyze"


def test_decide_does_not_run_from_next(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-072", title="No auto").step_intake()
    dec = _write_proposed_dec(tmp_path, "CHG-072")
    before = dec.read_text(encoding="utf-8")
    assert main(["next", str(tmp_path)]) == 1
    assert dec.read_text(encoding="utf-8") == before


def test_decide_rejects_without_flags(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    ret = main(["decide", str(tmp_path), "--status", "accepted"])
    _, err = capsys.readouterr()
    assert ret == 1
    assert "exactly one" in err


def test_hand_written_accepted_does_not_close_analyzed(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-073", title="Forge accept").step_intake().step_analyze()
    dec = _write_proposed_dec(tmp_path, "CHG-073")
    text = dec.read_text(encoding="utf-8").replace("status: proposed", "status: accepted")
    dec.write_text(text, encoding="utf-8")
    from deltafuse.core.fsm import check_gate

    errs = check_gate(builder.change_dir, "analyzed")
    assert any("without deltafuse decide" in e for e in errs)
    ret = main(["decide", str(builder.change_dir), "--decision", "DEC-0001", "--status", "accepted", "--note", "the answer"])
    assert ret == 1
    dec.write_text(text.replace("status: accepted", "status: proposed"), encoding="utf-8")
    assert main(["decide", str(builder.change_dir), "--decision", "DEC-0001", "--status", "accepted", "--note", "the answer"]) == 0
    assert check_gate(builder.change_dir, "analyzed") == []


def test_a_decision_is_answered_with_the_answer(tmp_path: Path, repo_root: Path, capsys):
    """3.4 П5 (A-2, owner's decision 11): `--note` is the answer, required when accepted and when rejected."""
    install(target_dir=tmp_path, framework_root=repo_root)
    dec = _write_proposed_dec(tmp_path, "CHG-074")
    for status in ("accepted", "rejected"):
        assert main(["decide", str(tmp_path), "--decision", "DEC-0001", "--status", status]) == 1
        assert "--note" in capsys.readouterr().err
    assert parse_frontmatter(dec.read_text(encoding="utf-8"))[0]["status"] == "proposed"  # nothing was written
    assert main(["decide", str(tmp_path), "--decision", "DEC-0001", "--status", "rejected", "--note", "500"]) == 0
    meta, _ = parse_frontmatter(dec.read_text(encoding="utf-8"))
    assert (meta["status"], meta["answer"]) == ("rejected", "500")


def test_bootstrap_decision_with_null_change(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    dec = _write_proposed_dec(tmp_path, "CHG-074")
    text = dec.read_text(encoding="utf-8").replace("change: CHG-074", "change: null")
    dec.write_text(text, encoding="utf-8")
    assert main(["decide", str(tmp_path), "--decision", "DEC-0001", "--status", "accepted", "--note", "the answer"]) == 0
    meta, _ = parse_frontmatter(dec.read_text(encoding="utf-8"))
    assert meta["status"] == "accepted"
    from deltafuse.core.receipts import product_records

    [record] = [r for r in product_records(tmp_path) if r["kind"] == "decide"]
    assert record["kind"] == "decide" and record["change"] is None
    assert record["act"] == {"subject": "decision:DEC-0001", "decision": "accepted", "note": "the answer"}
    assert meta["answer"] == "the answer"  # 3.4 П5: the answer is where the Worker reads
    assert record["who"]  # 3.4 П5: who decided


def test_hand_written_spec_accepted_does_not_close_specified(tmp_path: Path, repo_root: Path):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-075", title="Forge spec").step_intake().step_analyze()
    builder._core_advance("analyzed")
    spec_delta = (
        f"---\nchange: {builder.change_id}\n"
        "---\n\n## system.core\n\nSpec.\n"
    )
    (builder.change_dir / "spec-delta.md").write_text(spec_delta, encoding="utf-8")
    from deltafuse.core.fsm import check_gate

    errs = check_gate(builder.change_dir, "specified")
    # 3.4 П9: the field is not the verdict - the gate waits for the human's `decide` record.
    assert any("specified.verdict" in e and "waits for the human's verdict" in e for e in errs), errs
    builder.specify_slices()  # 3.4 П9: the human answers once every slice is specified
    spec_delta_proposed = spec_delta.replace("status: accepted", "status: proposed")
    (builder.change_dir / "spec-delta.md").write_text(spec_delta_proposed, encoding="utf-8")
    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 0
    assert check_gate(builder.change_dir, "specified") == []


def _spec_proposed(tmp_path: Path, repo_root: Path, change_id: str, delta_status: str):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title="Spec gate").step_intake().step_analyze()
    builder._core_advance("analyzed")
    (builder.change_dir / "spec-delta.md").write_text(
        # 3.4 П9: a spec delta holds no status; any other than `proposed` here is a hand-written one.
        f"---\nchange: {change_id}\n" + ("" if delta_status == "proposed" else f"status: {delta_status}\n")
        + "---\n\n## system.core\n\nSpec.\n",
        encoding="utf-8",
    )
    builder.specify_slices()  # every slice's Specify done: the Human Gate is next (3.4 П9)
    return builder


def _change_status(builder) -> str:
    """Where the Change stands: its last recorded gate (3.4 П9 - no status is stored)."""
    from deltafuse.core.gates import fold

    return str(fold(builder.change_dir).last_gate)


def test_decide_spec_accepted_applies_the_transition_with_a_receipt(tmp_path: Path, repo_root: Path):
    """decide --spec used to write 'specified' into change.yaml itself: no
    transition receipt, so the chain replay refused every later Core command and
    no step existed to repair it. 3.4 П9: the verdict, then the gate it lets through, recorded by the
    same loop `done` runs."""
    from deltafuse.core.fsm import check_gate
    from deltafuse.core.gates import fold
    from tests.fixtures.change_builder import flat_records

    builder = _spec_proposed(tmp_path, repo_root, "CHG-076", "proposed")
    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 0

    # 3.4 П9: the verdict, then the gate it lets through, recorded by the human's act.
    rows = flat_records(builder.change_dir)
    verdict = [r for r in rows if r.get("kind") == "decide"][-1]
    last = [r for r in rows if r.get("kind") == "gate"][-1]
    assert (verdict["subject"], verdict["decision"]) == ("spec", "accepted")
    assert last["gate"] == "specified" and last["by"] == "human" and last["seq"] > verdict["seq"]
    assert fold(builder.change_dir).chain_errors == []
    assert check_gate(builder.change_dir, "specified") == []


def test_advance_from_proposed_still_needs_the_spec_receipt(tmp_path: Path, repo_root: Path, capsys):
    """Opening specification-proposed -> specified in the gate table must not let
    the Worker skip the Human Gate: a hand-accepted spec-delta without decide's
    receipt still fails the gate, and the status does not move."""
    builder = _spec_proposed(tmp_path, repo_root, "CHG-077", "accepted")
    assert main(["done", str(builder.change_dir)]) == 1
    out, err = capsys.readouterr()
    # 3.4 П9: a spec delta holds no status; the `accepted` in it is no verdict - the gate waits for the human.
    assert "waits for the human's verdict" in out + err
    from deltafuse.core.gates import fold

    assert fold(builder.change_dir).held.get("specified") is None


def _analyzed_with_delta(tmp_path: Path, repo_root: Path, change_id: str, delta: str):
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id=change_id, title="Propose").step_intake().step_analyze()
    builder._core_advance("analyzed")
    (builder.change_dir / "spec-delta.md").write_text(delta, encoding="utf-8")
    return builder


def _propose(builder) -> int:
    """3.4 П9: the Worker says `done` for its slice; the specification reaches the human only once
    the delta passes the machine checks (`specified.delta`)."""
    return main(["done", str(builder.change_dir)])


def test_proposing_a_malformed_spec_delta_goes_back_to_the_worker(tmp_path: Path, repo_root: Path, capsys):
    """q0 runs M01-1 and M01-2: the model proposed spec-deltas without the
    frontmatter delimiters or without added/modified/removed. The Core let the
    proposal through, the Human Gate could neither accept nor fix it, and both
    runs died on specify. Proposing now requires the machine checks of the
    specified gate; the errors go to the Worker and the status stays put."""
    no_delimiters = _analyzed_with_delta(
        tmp_path / "a", repo_root, "CHG-078", "change: CHG-078\nstatus: proposed\n\n# Spec\n"
    )
    assert _propose(no_delimiters) == 1
    out, err = capsys.readouterr()
    # 3.4 П10: a spec-delta.md no write recorded is named a hand edit - the Worker writes it again.
    assert "spec-delta.md was written by hand" in out + err and "halt:" not in out
    assert _change_status(no_delimiters) == "analyzed"

    missing_ops = _analyzed_with_delta(
        tmp_path / "b", repo_root, "CHG-079",
        "---\nchange: CHG-079\nadded: []\n---\n\n## system.core\n\nSpec.\n",  # a list the Core computes now
    )
    assert _propose(missing_ops) == 1
    out, err = capsys.readouterr()
    assert "spec-delta.md was written by hand" in out + err and "halt:" not in out
    assert _change_status(missing_ops) == "analyzed"


def test_proposing_a_self_accepted_spec_delta_is_refused(tmp_path: Path, repo_root: Path, capsys):
    """A spec delta the Worker marked accepted itself. 3.4 П9: the field is not read - the proposal
    is the machine checks only, and the gate still waits for the human's own verdict."""
    from deltafuse.core.fsm import check_gate

    builder = _analyzed_with_delta(
        tmp_path, repo_root, "CHG-080",
        "---\nchange: CHG-080\n"
        "---\n\n## system.core\n\nSpec.\n",
    )
    _propose(builder)
    capsys.readouterr()
    errs = check_gate(builder.change_dir, "specified")
    assert any("specified.verdict" in e for e in errs), errs
    assert main(["done", str(builder.change_dir)]) == 1  # nothing more to record: the human's turn


def test_decide_spec_checks_before_it_records_an_acceptance(
    tmp_path: Path, repo_root: Path, capsys
):
    """F6: decide wrote the verdict and its receipt before any status check, so a
    Change that never reached specification-proposed got `status: accepted` plus
    a spec receipt and exit 0 - in the same run that printed the specified gate's
    errors. That is exactly what the propose-side check exists to prevent: a
    format error in front of the human, who can neither accept it nor fix it."""
    from deltafuse.core.receipts import records

    builder = _analyzed_with_delta(
        tmp_path, repo_root, "CHG-083",
        "---\nchange: CHG-083\nmodified: []\n"
        "---\n\n## system.core\n\nSpec.\n",  # 3.4 П10: a list the Core computes now
    )
    assert _change_status(builder) == "analyzed"  # the Worker never proposed

    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 1
    _, err = capsys.readouterr()
    assert "spec-delta.md was written by hand" in err

    text = (builder.change_dir / "spec-delta.md").read_text(encoding="utf-8")
    assert "status:" not in text  # 3.4 П9: decide never writes a status into spec-delta.md
    assert [r for r in records(builder.change_dir) if r.get("kind") == "decide"] == []
    assert _change_status(builder) == "analyzed"

    # Saying no is always available: a human must be able to reject a spec delta
    # the machine checks reject, so the pre-write check guards acceptance only. 3.4 П9: the
    # verdict is the record (void_from specified); spec-delta.md is not rewritten.
    assert main(["return", str(builder.change_dir), "--to", "specify", "--note", "the specification is wrong"]) == 0
    rejection = [r for r in records(builder.change_dir) if r.get("kind") == "decide"][-1]["act"]
    assert (rejection["decision"], rejection["void_from"]) == ("returned", "specified")


def test_decide_spec_reports_a_transition_that_did_not_land(tmp_path: Path, repo_root: Path, capsys):
    """If the spec delta breaks after the proposal, accepting it records the
    click but cannot move the Change. decide used to exit 0 with the errors on
    stderr, so the caller clicked the same gate again - 76 times in run M01-1."""
    builder = _spec_proposed(tmp_path, repo_root, "CHG-081", "proposed")
    delta = builder.change_dir / "spec-delta.md"
    delta.write_text(delta.read_text(encoding="utf-8").replace("---\n\n", "removed: []\n---\n\n", 1), encoding="utf-8")

    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 1
    _, err = capsys.readouterr()
    # 3.4 П9: the acceptance is refused before anything is written - the delta's own errors come
    # first (`open.package`), so the click cannot land on a Change that will not move.
    assert "nothing was written" in err and "spec-delta.md was written by hand" in err
    from deltafuse.core.receipts import records

    assert [r for r in records(builder.change_dir) if r.get("kind") == "decide"] == []


def test_worker_cannot_advance_a_proposed_spec_past_the_human(tmp_path: Path, repo_root: Path, capsys):
    """Campaign 20260921T072327Z: seven seconds after proposing, the model ran
    `deltafuse advance --gate specified` itself and the Change reached
    'specified' with spec-delta.md still 'proposed' and no spec receipt - the
    Human Gate skipped. Leaving specification-proposed needs the human's
    accepted verdict, recorded by decide."""
    builder = _spec_proposed(tmp_path, repo_root, "CHG-082", "proposed")
    assert main(["done", str(builder.change_dir)]) == 1
    out, err = capsys.readouterr()
    assert "waits for the human's verdict" in out + err
    from deltafuse.core.gates import fold

    assert fold(builder.change_dir).current == "specified"

    # The human's click is what moves it.
    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 0
    assert fold(builder.change_dir).held.get("specified") is not None
