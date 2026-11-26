"""3.4 П6 step 4: the static rules of `deltafuse check` on hand-built archives - R5 (a task guards a requirement
the specification no longer holds), R7 (a damaged journal), the archive before 3.4 (`legacy`), a live Change's
section in progress, and the exit codes and text."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from deltafuse.core import check, receipts
from deltafuse.core.spec_acceptance import sections_now
from tests.fixtures.check_kit import cli
from tests.fixtures.lifecycle_driver import git, product

REF = "docs/spec/core.md#REQ-01"


def _closed(root: Path, change_id: str, *, refs: list[str], converged: bool = True) -> Path:
    """An archived Change with one task whose Red froze `tests/test_base.py::test_base` and delivers *refs*."""
    from deltafuse.core.oracle import freeze_red_oracle

    folder = root / "docs" / "archive" / "changes" / change_id
    (folder / "tasks").mkdir(parents=True)
    (folder / "evidence" / "red").mkdir(parents=True)
    (folder / "change.yaml").write_text(yaml.safe_dump({"schema_version": 3, "id": change_id, "title": change_id,
                                                        "route": "code", "intent": "feature"}), encoding="utf-8")
    (folder / "tasks" / "TASK-001.md").write_text(f"---\nid: TASK-001\nspec_refs: {json.dumps(refs)}\n---\n",
                                                  encoding="utf-8")
    frozen = freeze_red_oracle(root, ["tests/test_base.py"], ["tests.test_base::test_base"],
                               test_files=["tests/test_base.py"])
    (folder / "evidence" / "red" / "TASK-001.yaml").write_text(yaml.safe_dump({
        "result": "expected-failure", "tests": {"failed": ["tests.test_base::test_base"]},
        "red_oracle_tests": frozen}), encoding="utf-8")
    gates = ("intake", "analyzed", "specified", "decomposed", "declared", "implemented", "converged")
    for gate in gates if converged else gates[:3]:
        receipts.append(folder, change=change_id, kind="gate", act={"gate": gate})
    return folder


def _static(root: Path) -> list[dict]:
    return check.static_findings(check.Tree(root))


def test_a_task_that_guards_a_removed_requirement_is_red(tmp_path: Path):
    root = product(tmp_path / "p")
    _closed(root, "CHG-001", refs=[REF])
    assert _static(root) == []
    (root / "docs" / "spec" / "core.md").write_text("# Core\n\n## REQ-09\n\nOther.\n", encoding="utf-8")
    assert [(f["rule"], f["requirement"]) for f in _static(root)] == [("ref-missing", REF)]


def test_a_change_the_human_closed_before_converged_pins_no_test(tmp_path: Path):
    root = product(tmp_path / "p")
    _closed(root, "CHG-001", refs=["docs/spec/core.md#REQ-77"], converged=False)
    assert _static(root) == []


def test_a_frozen_test_moved_is_named_by_its_change_and_task(tmp_path: Path):
    root = product(tmp_path / "p")
    _closed(root, "CHG-001", refs=[REF])
    (root / "tests" / "test_base.py").write_text("def test_base():\n    assert 1\n", encoding="utf-8")
    [found] = _static(root)
    assert (found["rule"], found["change"], found["task"]) == ("frozen-moved", "CHG-001", "TASK-001"), found
    assert "test_base" in found["moved"]


def test_a_damaged_journal_is_a_finding(tmp_path: Path):
    root = product(tmp_path / "p")
    folder = _closed(root, "CHG-001", refs=[REF])
    journal = receipts.journal_path(folder)
    lines = journal.read_text(encoding="utf-8").splitlines(keepends=True)
    journal.write_text("".join(lines[:2] + lines[3:]), encoding="utf-8")  # a record removed
    assert [f["rule"] for f in _static(root)] == ["journal"]


def test_an_archive_before_3_4_is_counted_not_judged(tmp_path: Path):
    root = product(tmp_path / "p")
    old = root / "docs" / "archive" / "changes" / "2026-10-01-CHG-101"
    old.mkdir(parents=True)
    (old / "change.yaml").write_text("id: CHG-101\n", encoding="utf-8")
    tree = check.Tree(root)
    assert (tree.legacy, tree.closed, check.static_findings(tree)) == (1, [], [])


def test_a_section_a_live_change_is_changing_is_its_own(tmp_path: Path):
    """A live Change's edit of a section another Change accepted is its Specify's to judge, not a finding."""
    from deltafuse.core.scaffold import scaffold_change

    root = product(tmp_path / "p")
    folder = root / "docs" / "archive" / "changes" / "CHG-001"
    folder.mkdir(parents=True)
    (folder / "change.yaml").write_text("schema_version: 3\nid: CHG-001\ntitle: A\nroute: code\nintent: feature\n",
                                        encoding="utf-8")
    receipts.append(folder, change="CHG-001", kind="decide", by="human",
                    act={"subject": "spec", "decision": "accepted", "delta": {REF: sections_now(root)[REF]}})
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "A")
    scaffold_change(root, "CHG-002", title="B")
    spec = root / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("MUST calculate", "MUST calculate twice"),
                    encoding="utf-8")
    assert _static(root) == []
    import shutil

    shutil.rmtree(root / "docs" / "changes" / "CHG-002")  # the same edit without the Change: nobody accepted it
    [found] = _static(root)
    assert (found["rule"], found["section"], [h["by"] for h in found["heads"]]) == ("section", REF, ["CHG-001"])


def test_the_exit_codes_and_the_text(tmp_path: Path):
    root = product(tmp_path / "p")
    code, out = cli(root, "check", root, "--ci")
    assert code == 0 and "check: green over 0 closed Changes" in out, out
    _closed(root, "CHG-001", refs=[REF])
    (root / "docs" / "spec" / "core.md").write_text("# Core\n", encoding="utf-8")
    code, out = cli(root, "check", root, "--ci")
    assert code == 1 and "check: ref-missing CHG-001 TASK-001 delivers docs/spec/core.md#REQ-01" in out, out
    assert "check: red - 1 finding over 1 closed Changes" in out, out
    code, out = cli(tmp_path, "check", tmp_path / "nowhere", "--ci", "--json")
    assert code == 2 and json.loads(out[out.find("{"):])["exit"] == 2, out


# --- step 5: the run ------------------------------------------------------------------------------------


def test_a_failing_test_no_change_froze_is_the_suites_finding(tmp_path: Path):
    """R4: the whole suite passes, but for the Red tests of live tasks without a Green."""
    root = product(tmp_path / "p")
    (root / "tests" / "test_human.py").write_text("def test_human():\n    assert False, 'the human broke it'\n",
                                                  encoding="utf-8")
    data = check.judge(root)
    assert data["exit"] == 1, data
    [found] = data["findings"]
    assert (found["rule"], found["test"], found["red"]) == ("suite-failed", "tests.test_human::test_human",
                                                            "assertion"), found
    assert data["suite"]["passed"] == 1 and data["suite"]["failed"] == 1, data["suite"]


def test_a_frozen_test_that_fails_is_named_by_its_change_task_and_requirement(tmp_path: Path):
    """R3: a frozen test of a closed Change fails - named by the Change, its task and the requirement."""
    root = product(tmp_path / "p")
    (root / "tests" / "test_base.py").write_text(
        "from pathlib import Path\n\n\ndef test_base():\n"
        "    assert 'X = 1' in Path('src/calc.py').read_text(encoding='utf-8')\n", encoding="utf-8")
    _closed(root, "CHG-001", refs=[REF])
    assert check.judge(root)["exit"] == 0
    (root / "src" / "calc.py").write_text("X = 2\n", encoding="utf-8")
    data = check.judge(root)
    assert data["exit"] == 1, data
    [found] = data["findings"]
    assert (found["rule"], found["change"], found["task"], found["test"], found["requirements"]) == (
        "frozen-failed", "CHG-001", "TASK-001", "tests.test_base::test_base", [REF]), found
    assert found["red"] == "assertion", found


def test_frozen_tests_without_test_templates_cannot_be_judged(tmp_path: Path):
    root = product(tmp_path / "p")
    _closed(root, "CHG-001", refs=[REF])
    config = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    del data["workflow"]["tests"]
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    found = check.judge(root)
    assert found["exit"] == 2 and "workflow.tests" in found["error"], found


# --- step 6: the record, the intake, `next` -------------------------------------------------------------


def _next(root: Path) -> dict:
    code, out = cli(root, "next", root, "--json")
    return json.loads(out[out.find("{"):out.rfind("}") + 1])


def test_next_asks_for_a_check_of_a_tree_that_has_none_and_ci_writes_nothing(tmp_path: Path):
    root = product(tmp_path / "p")
    assert _next(root)["halt"]["kind"] == "done"  # no closed Change: nothing to check
    _closed(root, "CHG-001", refs=[REF])
    data = _next(root)
    assert (data["requirement"]["id"], data["requirement"]["owner"], data["do"]) == (
        "product.check", "worker", ["deltafuse check <product-root>"]), data
    assert cli(root, "check", root, "--ci")[0] == 0
    assert not (root / ".deltafuse" / "tmp" / "check").exists() and _next(root)["requirement"]["id"] == "product.check"
    assert cli(root, "check", root)[0] == 0
    record = check.record_of(root)
    assert record is not None and record["exit"] == 0 and record["tree"] == check.tree_key(root), record
    assert _next(root)["halt"]["kind"] == "done"
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a commit changes no tree")
    assert _next(root)["halt"]["kind"] == "done"
    (root / "src" / "calc.py").write_text("X = 1\nY = 2\n", encoding="utf-8")  # a hand edit: another tree
    assert _next(root)["requirement"]["id"] == "product.check"


def test_a_red_check_writes_one_intake_and_next_proposes_a_bugfix(tmp_path: Path):
    root = product(tmp_path / "p")
    _closed(root, "CHG-001", refs=[REF])
    (root / "docs" / "spec" / "core.md").write_text("# Core\n", encoding="utf-8")
    code, out = cli(root, "check", root, "--json")
    data = json.loads(out[out.find("{"):out.rfind("}") + 1])
    assert code == 1 and data["intake"].startswith("docs/intake/check-"), data
    text = (root / data["intake"]).read_text(encoding="utf-8")
    assert "source: check" in text and "intent: bugfix" in text and "ref-missing" in text, text
    assert check.check_intakes(root) == [data["intake"]]
    assert cli(root, "check", root)[0] == 1 and check.check_intakes(root) == [data["intake"]]  # replaced, one
    answer = _next(root)
    assert answer["intake_pending"] and answer["do"] == [
        'deltafuse new <product-root> --title "<title>" --intent bugfix'], answer
