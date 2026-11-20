"""3.4 П2, step 5: phases at the gates - the difference of manifests since the step began, without git.

A step's writes are judged at its gate (`<gate>.phase`), among the paths of the Change's own write set
and directory; what lies in no set is the scope's (`<gate>.scope`). Between gates nothing is judged
(owner's decision 2).
"""

from __future__ import annotations

import shutil
import sys

import yaml

from deltafuse.core import gates
from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, ORACLE, TASK_FIELDS, cli, commit, git, product_at, put, rmtree, walk, write,
)

RUN = [sys.executable, "tests/test_banner.py"]


def _answer(change, rid: str):
    gate = rid.split(".", 1)[0]
    return next(a for a in gates.gate_answers(gates.Ctx(change), gate) if a.id == rid)


def _done(change) -> tuple[int, str]:
    return cli("done", change, check=False)


def test_declare_writing_code_outside_its_set_is_refused_and_passes_once_restored(product_at):
    root, change = product_at("decomposed")
    put(root, "tests/test_banner.py", ORACLE)
    put(root, "src/existing.py", "X = 'Declare wrote it'\n")
    cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN)
    code, out = _done(change)
    assert code == 1 and "src/existing.py" in out and "declared" not in gates.fold(change).held, out
    put(root, "src/existing.py", "X = 1\n")
    code, out = _done(change)
    assert code == 0 and "declared" in gates.fold(change).held, out


def test_a_stub_of_the_tasks_own_path_passes_declare(product_at):
    """A compiled language needs the symbol before a test of it compiles: Declare writes the stub its
    task names in `allowed_paths`."""
    root, change = product_at("decomposed")
    put(root, "tests/test_banner.py", ORACLE)
    put(root, "src/app.py", "def banner():\n    raise NotImplementedError\n")
    cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN)
    code, out = _done(change)
    assert code == 0 and "declared" in gates.fold(change).held, out


def test_verify_writing_product_code_is_refused(product_at):
    """Owner's decision 9: Verify does not write the product (`converged.phase`)."""
    root, change = product_at("implemented")
    put(root, "src/app.py", "BANNER = 'hello, again'\n")
    answer = _answer(change, "converged.phase")
    assert answer.outcome is not None and any("src/app.py" in e for e in answer.outcome.errors), answer.outcome


def test_a_hand_removed_record_of_the_change_is_its_phases_to_judge(product_at):
    root, change = product_at("implemented")
    (change / "evidence" / "green" / "TASK-001.yaml").unlink()  # nobody decided this
    answer = _answer(change, "converged.phase")
    assert answer.outcome is not None and any("evidence/green/TASK-001.yaml" in e for e in answer.outcome.errors)


def test_a_decision_in_the_change_does_not_refuse_red(product_at):
    """A-5: the Writer's Decision (docs/decisions/DEC-*.md) sat in Red's git-computed changed_paths,
    and Red was refused as outside the Declare contract. changed_paths are the Change's own set's
    paths changed since the step began, from the manifests."""
    root, change = product_at("decomposed")
    code, out = write(root, "decision", {"identity": "new", "fields": {
        "title": "Store the banner in a constant", "kind": "architecture",
        "affects": {"capabilities": ["system.core"], "spec_refs": ["docs/spec/core.md"]}}, "body": "Why."},
        check=False)
    assert code == 0, out
    put(root, "tests/test_banner.py", ORACLE)
    code, out = cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN, check=False)
    assert "docs/decisions" not in out, out
    red = yaml.safe_load((change / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert red["changed_paths"] == ["tests/test_banner.py"], red["changed_paths"]


def test_a_test_committed_mid_declare_is_still_in_reds_changed_paths(product_at):
    """`git diff HEAD` lost a test committed in the middle of Declare, and the Red oracle froze nothing."""
    root, change = product_at("decomposed")
    put(root, "tests/test_banner.py", ORACLE)
    commit(root, "the test")
    cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN)
    red = yaml.safe_load((change / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert "tests/test_banner.py" in red["changed_paths"]
    assert red.get("red_oracle_tests") or red.get("red_oracle"), red


def test_phases_are_judged_without_git(product_at):
    root, change = product_at("specified")
    rmtree(root / ".git")
    cfg = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data.setdefault("project", {})["baseline"] = "accepted"
    cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    write(root, "task", {"identity": "TASK-001", "fields": TASK_FIELDS, "body": "Print the banner."})
    spec = root / "docs" / "spec" / "core.md"
    accepted = spec.read_bytes()
    spec.write_bytes(accepted + b"\nDecompose wrote this.\n")
    code, out = _done(change)
    assert code == 1 and "docs/spec/core.md" in out and "decomposed" not in gates.fold(change).held, out
    spec.write_bytes(accepted)
    code, out = _done(change)
    assert code == 0, out
    record = gates.fold(change).held["decomposed"]
    assert record["act"]["leash"]["checked"] is False and "git" in record["act"]["leash"]["reason"], record["act"]


def test_a_new_changes_own_directory_holds_only_what_intake_writes(product_at):
    """FW-11: `*` in a Change glob is one segment - deep files of a Change are no Intake writes."""
    root, _ = product_at("converged")
    cli("new", root, "CHG-702-second", "--title", "Second")
    change = root / "docs" / "changes" / "CHG-702-second"
    put(root, f"docs/changes/CHG-702-second/deep/nested/request.md", "nested\n")
    put(root, f"docs/changes/CHG-702-second/deep/change.yaml", "id: CHG-999\n")
    answer = _answer(change, "intake.phase")
    named = [e for e in answer.outcome.errors if "/deep/" in e] if answer.outcome is not None else []
    assert len(named) == 2, answer.outcome


def test_a_change_file_removed_in_verify_is_refused_and_the_change_stays(product_at):
    """FW-4's twin: a file of the Change that is in neither place was deleted - the `converged` gate's
    phase refuses it, so the Change is not closed to the archive with the file missing."""
    root, change = product_at("implemented")
    put(root, f"docs/changes/{CHANGE}/verification.md", "# Change Verification\n\n- Outcome: `converged`\n")
    cli("evidence", change, "--phase", "verification", "--", *RUN)
    (change / "request.md").unlink()
    code, out = _done(change)
    assert code == 1 and "request.md" in out and change.is_dir(), out
