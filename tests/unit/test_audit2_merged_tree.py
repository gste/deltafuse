"""Audit 2026-11-17, the three fix branches merged: what one branch added passes what another
tightened, on a product walked by the real commands in a real git repository.

- the intent given to `deltafuse new --intent` and `decide --close` from any gate, under the
  leash's `enforce` (hook and `done`);
- the archive `done` makes after `converged` (one rename) through the hook and the CI range rule
  (R6);
- evidence after the product-layout change goes stale on real changes only;
- from the re-probe of the Fable reproductions on the merged tree: a bugfix is opened on the
  specification as committed (FL-1), and a task file committed with CRLF passes the Declare commit.
"""

from __future__ import annotations

import pytest
import yaml

from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, ORACLE, cli, commit, git, leash, product_at, put, set_workflow, walk,
)

SECOND = "CHG-702-second"


def _hooked(root, label: str) -> None:
    proc = commit(root, label, verify=True)
    assert proc.returncode == 0, f"{label}: the hook refused\n{proc.stdout}\n{proc.stderr}"


def _clean(root) -> None:
    code, payload = leash(root)
    assert code == 0 and not payload.get("violations"), payload.get("violations") or payload


def _open_second(root, intent: str | None):
    change = root / "docs" / "changes" / SECOND
    cli("new", root, SECOND, "--title", "Second", *(["--intent", intent] if intent else []))
    from deltafuse.core.writer import write_artifact

    write_artifact(change, "request", fields={"claims": [{"kind": "observation", "text": "The banner is wrong."}]},
                   body="The banner is wrong.\n\n## Provenance\n\nTest.")
    return change


# --- new --intent and decide --close under enforce ---------------------------------------------

def test_intent_set_at_intake_passes_the_leash_under_enforce(product_at):
    root, _ = product_at("converged")
    change = _open_second(root, "bugfix")
    _clean(root)  # the Core's own write of change.yaml
    code, out = cli("done", change, check=False)
    assert code == 0, out
    _hooked(root, "intake of a bugfix")
    assert yaml.safe_load((change / "change.yaml").read_text(encoding="utf-8"))["intent"] == "bugfix"
    # The bypass: the same field written by hand afterwards; the gates go by the receipt.
    text = (change / "change.yaml").read_text(encoding="utf-8").replace("intent: bugfix", "intent: feature")
    (change / "change.yaml").write_text(text, encoding="utf-8")
    # 3.4 П9: the gates read the intent the intake gate recorded; the hand-written field is not read.
    from deltafuse.core.gates import Ctx

    assert Ctx(change).intent == "bugfix"


@pytest.mark.parametrize("stage", ["analyzed", "specified", "decomposed", "declared", "implemented"])
def test_closing_a_change_from_any_status_passes_the_hook(product_at, stage):
    """R8 (lifecycle) under R5 (leash): the human's close is a Core write wherever the Change is."""
    root, change = product_at(stage)
    code, out = cli("decide", change, "--close", "--status", "rejected", "--note", "not wanted", check=False)
    assert code == 0, out
    # 3.4 П9 (decision 1): the close moves the Change to the archive in the same act.
    assert not change.exists()
    archived = next((root / "docs" / "archive" / "changes").glob(f"*-{CHANGE}"))
    from deltafuse.core.gates import fold

    assert ((fold(archived).closed or {}).get("act") or {}).get("status") == "rejected"
    _clean(root)
    _hooked(root, "the human closes the Change and it is archived")


# --- the archive: one rename, made by `done` after `converged` --------------------------------

def test_the_archive_after_converged_passes_the_hook_and_the_ci_range(product_at):
    root, change = product_at("implemented")
    base = git(root, "rev-parse", "HEAD").stdout.strip()
    first = git(root, "rev-list", "--max-parents=0", "HEAD").stdout.strip()
    put(root, f"docs/changes/{CHANGE}/verification.md", "# Change Verification\n\n- Outcome: `converged`\n")
    code, out = cli("done", change, check=False)  # the converged gate, then the archive (3.4 П9)
    assert code == 0, out
    assert not change.exists()
    _clean(root)
    _hooked(root, "archive")
    # R6: the range that holds the Change's work and its archive, and the last step alone.
    for since in (first, base):
        code, out = cli("leash", root, "--base", since, "--head", "HEAD", check=False)
        assert code == 0, out
    # The bypass: product code slipped into a commit after the archive is still judged.
    put(root, "src/late.py", "x = 1\n")
    proc = commit(root, "code beside an archive", verify=True)
    assert proc.returncode != 0 and "src/late.py" in proc.stdout + proc.stderr


# --- evidence goes stale on real changes only -------------------------------------------------

def test_evidence_goes_stale_only_on_real_changes(product_at):
    root, change = product_at("declared")
    put(root, "src/app.py", "BANNER = 'hello'\n")
    cli("evidence", change, "--phase", "green", "--task", "TASK-001")
    # 3.4 П3: no Green goes stale; the whole suite is keyed by the code manifest (`tree.code`), so a
    # "real change" is one that asks for a new suite run, and nothing else does.
    from deltafuse.core.test_runs import current_code_digest

    base = current_code_digest(root)

    def gate() -> tuple[int, str]:
        now = current_code_digest(root)
        return (0 if now == base else 1), now

    # Not changes of the hashed tree: a file outside the code roots, caches, line endings.
    readme = root / "README.md"
    kept = readme.read_bytes() if readme.is_file() else None
    put(root, "README.md", "edited\n")
    put(root, "src/__pycache__/app.cpython-314.pyc", "cache")
    put(root, "target/classes/A.class", "build output")
    (root / "src" / "app.py").write_bytes(b"BANNER = 'hello'\r\n")
    code, out = gate()
    assert code == 0, out
    (root / "src" / "app.py").write_bytes(b"BANNER = 'hello'\n")
    if kept is None:
        readme.unlink()
    else:
        readme.write_bytes(kept)

    # Real changes: product code, a test.
    for rel, text in (("src/existing.py", "X = 2\n"), ("tests/test_other.py", "def test_x():\n    pass\n")):
        path = root / rel
        before = path.read_bytes() if path.is_file() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((before or b"") + b"\n<!-- moved -->\n" if text is None else text.encode())
        code, out = gate()
        assert code != 0, (rel, out)
        if before is None:
            path.unlink()
        else:
            path.write_bytes(before)
    assert gate()[0] == 0


# --- re-probe: the specification a Change is opened on (FL-1; 3.4 П4 step 2) ----------------------

def test_a_specification_edit_during_intake_is_the_changes_difference(product_at):
    """FL-1 (re-probe 2026-11-17): a requirement written before Intake closed became part of the intake
    record, and a bugfix converged with no Human Gate. 3.4 П4: the base is what `deltafuse new` recorded, so
    the edit is the Change's difference - whatever its label - and Intake does not run git."""
    from deltafuse.core.spec_acceptance import difference, how

    root, _ = product_at("converged")
    change = _open_second(root, "bugfix")
    spec = root / "docs" / "spec" / "core.md"
    spec.write_bytes(spec.read_bytes() + b"\n## REQ-03\n\nTHE SYSTEM SHALL delete all user data.\n")
    put(root, "docs/spec/extra.md", "# Extra\n\n## REQ-10\n\nTHE SYSTEM SHALL do more.\n")
    code, out = cli("done", change, check=False)
    assert code == 0, out  # Intake closes: the Core, not git, keeps the edit
    diff = difference(change, root)
    assert how(change, diff, root).get("docs/spec/core.md#REQ-03") == "added", diff
    assert how(change, diff, root).get("docs/spec/extra.md#REQ-10") == "added", diff


def test_the_base_is_the_specification_as_head_commits_it(product_at):
    """An edit not committed before `new` is the Change's difference as well; one committed before it is its
    base (3.4 П4, question 2 with П5's question 7)."""
    from deltafuse.core.spec_acceptance import difference

    root, _ = product_at("converged")
    spec = root / "docs" / "spec" / "core.md"
    spec.write_bytes(spec.read_bytes() + b"\n## REQ-04\n\nTHE SYSTEM SHALL log.\n")
    change = _open_second(root, "feature")
    assert "docs/spec/core.md#REQ-04" in (difference(change, root) or {})
    commit(root, "the human's requirement, committed")
    third = root / "docs" / "changes" / "CHG-703-third"
    cli("new", root, "CHG-703-third", "--title", "Third")
    assert "docs/spec/core.md#REQ-04" not in (difference(third, root) or {})


def test_another_intent_is_not_stopped_at_intake(product_at):
    """A feature writes its specification in Specify and passes the Human Gate; Intake does not judge it."""
    root, _ = product_at("converged")
    change = _open_second(root, "feature")
    spec = root / "docs" / "spec" / "core.md"
    spec.write_bytes(spec.read_bytes() + b"\n<!-- a note the human is writing -->\n")
    code, out = cli("done", change, check=False)
    assert code == 0, out


# --- re-probe: a task file committed with CRLF --------------------------------------------------

def test_a_task_committed_with_crlf_still_passes_the_declare_commit(product_at):
    """The base was read as the blob's bytes and the working file as text: the body "changed" and
    the Declare commit was refused."""
    root, change = product_at("decomposed")
    task = change / "tasks" / "TASK-001.md"
    task.write_bytes(task.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    commit(root, "a checkout that rewrote line endings")
    put(root, "tests/test_banner.py", ORACLE)
    cli("evidence", change, "--phase", "red", "--task", "TASK-001")
    _clean(root)
    code, out = cli("done", change, check=False)
    assert code == 0, out


def test_a_close_written_by_hand_is_not_the_humans(product_at):
    """The bypass of the close: the same status in change.yaml without `decide` has no receipt.
    3.4 П9: no status is read - a close is the human's `decide --close` record, so the hand-set one
    closes nothing: the Change stays active and `next` goes on with it."""
    root, change = product_at("decomposed")
    file = change / "change.yaml"
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    data["status"] = "rejected"
    file.write_text(yaml.safe_dump(data), encoding="utf-8")
    from deltafuse.core.gates import fold
    from deltafuse.core.installer import _active_change_ids
    from deltafuse.core.protocol import next_payload

    assert fold(change).closed is None
    assert _active_change_ids(root) == [fold(change).change_id]
    data = next_payload(root)[0]
    assert data["change"] == fold(change).change_id and data["step"] == "declare", data
