"""3.4 П1 (B-1): parallel Changes on two branches merge without a conflict.

Until 3.3 every Change appended to the shared `.deltafuse/transitions.jsonl` and
`gate-journal.jsonl` (with `journal-head`): two branches each running a Change always conflicted
there, and any resolution broke the chain. Now a Change's records live in its own directory
(`receipts.jsonl`, `manifests/`, `snapshots/`) and go to the archive with it; a verdict on a
Decision without a Change is a product-level file of its own. A Python product, the CLI end to end.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from deltafuse.core import receipts
from deltafuse.core.installer import install
from tests.fixtures.leash_walk import REPO_ROOT, cli, commit, env, git, leash, put, set_workflow, write

# The human's test templates: the Core runs the tests itself (3.4 П3).
TESTS = {"kind": "pytest", "suite": f"{Path(sys.executable).as_posix()} -m pytest tests -q",
         "select": f"{Path(sys.executable).as_posix()} -m pytest {{tests}}"}
CATALOG = {"schema_version": 3, "domains": {"system": {"summary": "Core system", "capabilities": {
    name: {"summary": f"Part {name}", "spec": [f"docs/spec/{name}.md"], "code_roots": ["src"]}
    for name in ("alpha", "beta", "gamma")}}}}


def _base(root: Path) -> str:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    install(target_dir=root, framework_root=REPO_ROOT)
    set_workflow(root, leash="enforce", tests=TESTS)
    install(target_dir=root, framework_root=REPO_ROOT)  # the enforce hook
    for name in ("alpha", "beta", "gamma"):
        put(root, f"docs/spec/{name}.md", f"# {name}\n\n## REQ-01\n\nThe system MUST have {name}.\n")
    put(root, "docs/spec/_capabilities.yaml", yaml.safe_dump(CATALOG, sort_keys=False))
    put(root, "src/existing.py", "X = 1\n")
    put(root, "tests/test_existing.py", "def test_existing():\n    assert True\n")
    gitignore = root / ".gitignore"
    gitignore.write_text(gitignore.read_text(encoding="utf-8") + "__pycache__/\n*.pyc\n.pytest_cache/\n",
                         encoding="utf-8", newline="\n")
    commit(root, "base")
    return git(root, "rev-parse", "HEAD").stdout.strip()


def _hooked(root: Path, label: str) -> None:
    proc = commit(root, label, verify=True)
    assert proc.returncode == 0, f"{label}: {proc.stdout}{proc.stderr}"


def _new(root: Path, change_id: str, part: str) -> Path:
    change = root / "docs" / "changes" / change_id
    cli("new", root, change_id, "--title", f"Part {part}")
    request = change / "request.md"
    request.write_text(request.read_text(encoding="utf-8") + f"\nAdd {part}.\n\n## Provenance\n\nTest.\n\n"
                       f"## Claims\n\n- CR-001 (expectation): the system offers {part}.\n", encoding="utf-8")
    cli("done", change)  # Intake closes
    return change


def _to_declared(root: Path, change_id: str, part: str, *, label=None, extra: tuple[str, ...] = ()) -> Path:
    """Intake .. declaring; ``label(stage)`` commits a stage when given (intermediate commits); ``extra``
    are more `allowed_paths` of its task (a shared `pom.xml`)."""
    step = label or (lambda stage: None)
    change = _new(root, change_id, part)
    step("intake")
    write(root, "routing", {"identity": "routing", "fields": {"route": "code", "claims": {
        "CR-001": {"summary": part, "primary_capability": f"system.{part}", "related_capabilities": [],
                   "policies": [], "confidence": "high"}}}}, change=change)
    write(root, "slice", {"identity": "SLICE-01", "fields": {
        "title": part, "primary_capability": f"system.{part}", "claims": ["CR-001"],
        "spec_refs": [f"docs/spec/{part}.md"]}, "body": f"Offer {part}."}, change=change)
    cli("done", change)  # the analyzed gate
    step("analyzed")
    spec = root / "docs" / "spec" / f"{part}.md"
    spec.write_text(spec.read_text(encoding="utf-8") + f"\n## REQ-02\n\nTHE SYSTEM SHALL offer {part}.\n",
                    encoding="utf-8")
    write(root, "spec-delta", {"identity": "spec-delta", "fields": {
        "slices": ["SLICE-01"], "added": [f"docs/spec/{part}.md#REQ-02"], "modified": [], "removed": []},
        "body": f"## SLICE-01\n\nAdds REQ-02 of {part}."}, change=change)
    cli("done", change)  # SLICE-01 specified; the human's verdict next
    cli("decide", change, "--spec", "--status", "accepted")
    step("specified")
    write(root, "task", {"identity": "TASK-001", "fields": {
        "slice": "SLICE-01", "title": f"Offer {part}", "kind": "feature", "depends_on": [],
        "requirement_delta": "added", "spec_refs": [f"docs/spec/{part}.md#REQ-02"], "design_ref": None,
        "allowed_paths": [f"src/{part}.py", f"tests/test_{part}.py", *extra], "forbidden_paths": []},
        "body": f"Offer {part}. Oracle: tests/test_{part}.py."}, change=change)
    cli("done", change)  # Decompose closes
    step("decomposed")
    put(root, f"tests/test_{part}.py",
        f"from pathlib import Path\n\n\ndef test_{part}():\n"
        f"    assert Path('src/{part}.py').is_file() and 'OFFER' in Path('src/{part}.py').read_text()\n")
    cli("evidence", change, "--phase", "red", "--task", "TASK-001")
    cli("done", change)  # the declared gate
    step("declared")
    return change


def _to_archive(root: Path, change: Path, part: str, *, label=None) -> Path:
    step = label or (lambda stage: None)
    put(root, f"src/{part}.py", f"OFFER = '{part}'\n")
    cli("evidence", change, "--phase", "green", "--task", "TASK-001")
    cli("done", change)  # the implemented gate: the Core runs the whole suite in it
    step("implemented")
    put(root, f"{change.relative_to(root).as_posix()}/verification.md", "# Change Verification\n\n- Outcome: `converged`\n")
    cli("done", change)  # the converged gate: the Change goes to the archive (3.4 П9)
    return next((root / "docs" / "archive" / "changes").glob(f"*-{change.name}"))


def _decision(root: Path, number: str) -> None:
    put(root, f"docs/decisions/DEC-{number}-choice.md",
        f"---\nid: DEC-{number}\nstatus: proposed\nchange: null\ntitle: Choice {number}\n---\n\n# Choice {number}\n\nUse X.\n")
    cli("decide", root, "--decision", f"DEC-{number}", "--status", "accepted")


def _archived(root: Path) -> dict[str, Path]:
    return receipts.change_dirs(root)


def _chains_intact(root: Path) -> None:
    for change_id, folder in _archived(root).items():
        assert receipts.chain_errors(folder, change_id) == [], change_id


def test_two_branches_each_archive_a_change_and_merge_clean(tmp_path: Path):
    root = tmp_path / "p"
    base = _base(root)
    git(root, "checkout", "-q", "-b", "b")
    change = _to_declared(root, "CHG-003", "beta")
    _to_archive(root, change, "beta")
    _decision(root, "0003")
    _hooked(root, "CHG-003 in one commit")
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-q", "-b", "a")
    change = _to_declared(root, "CHG-002", "alpha")
    _to_archive(root, change, "alpha")
    _decision(root, "0002")
    _hooked(root, "CHG-002 in one commit")

    merged = git(root, "merge", "--no-edit", "b", check=False)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    head = git(root, "rev-parse", "HEAD").stdout.strip()
    code, data = leash(root, "--base", base, "--head", head)
    assert code == 0 and data["violations"] == [], data
    assert {"CHG-002", "CHG-003"} <= set(_archived(root))
    _chains_intact(root)
    assert len([r for r in receipts.product_records(root) if r["kind"] == "decide"]) == 2
    code, out = cli("next", root, "--json", check=False)
    answer = json.loads(out[out.index("{"):out.rindex("}") + 1])
    # Nothing halted: no Change is active or waits, the only halt is "no work left".
    assert code == 0 and answer["change"] is None and answer["waiting"] == [], out
    assert (answer["halt"] or {}).get("kind") in (None, "done"), out
    change = _new(root, "CHG-004", "gamma")
    from deltafuse.core.gates import fold

    assert fold(change).last_gate == "intake"  # Intake closed by its records; no status is stored

    # Negative: a "resolution" that drops a line of an archived Change's journal is a chain error
    # naming the Change and the record.
    journal = next(iter(_archived(root)["CHG-002"].glob("receipts.jsonl")))
    lines = journal.read_text(encoding="utf-8").splitlines()
    journal.write_text("".join(line + "\n" for line in lines[:3] + lines[4:]), encoding="utf-8")
    code, data = leash(root, "--base", base)
    assert code != 0
    assert any("CHG-002" in v and "seq" in v for v in data["violations"]), data


def test_active_changes_merge_mid_implement_and_both_go_on(tmp_path: Path):
    """Commits in the middle of a Change, a revert, and a squash merge change nothing in the verdict."""
    root = tmp_path / "p"
    base = _base(root)
    git(root, "checkout", "-q", "-b", "b")
    _to_declared(root, "CHG-003", "beta")
    _hooked(root, "CHG-003 up to Implement")
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-q", "-b", "a")
    _to_declared(root, "CHG-002", "alpha", label=lambda stage: _hooked(root, f"CHG-002 {stage}"))
    put(root, "docs/intake/note.md", "a note\n")
    _hooked(root, "a note")
    git(root, "revert", "--no-edit", "HEAD")

    merged = git(root, "merge", "--squash", "b", check=False)
    assert merged.returncode == 0, merged.stdout + merged.stderr
    _hooked(root, "squash b")
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data
    _chains_intact(root)
    # The merged tree in a clone with core.autocrlf=true reads the same.
    clone = tmp_path / "clone"
    subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "-q", str(root), str(clone)], check=True,
                   capture_output=True, env=env())
    git(clone, "config", "core.autocrlf", "true")
    _chains_intact(clone)
    code, data = leash(clone, "--base", base, "--head", "HEAD")
    assert code == 0 and data["violations"] == [], data

    # Both Changes go on from where they were: the queue hands each its Implement step, and each
    # records its Green on the merged tree, then both go to the archive in one tree: each gate judges its
    # own write set (3.4 П2). A lagging Change's Red in the other's suite run is
    # test_a_lagging_changes_red_is_expected_in_the_other_changes_suite.
    code, out = cli("next", root, "--json", check=False)
    answer = json.loads(out[out.index("{"):out.rindex("}") + 1])
    assert code == 0 and (answer["change"], answer["step"]) == ("CHG-002", "implement"), out
    assert {"change": "CHG-003", "requirement": "implemented.green", "owner": "worker"} in answer["waiting"], out
    for change_id, part in (("CHG-002", "alpha"), ("CHG-003", "beta")):
        put(root, f"src/{part}.py", f"OFFER = '{part}'\n")
        change = root / "docs" / "changes" / change_id
        cli("evidence", change, "--phase", "green", "--task", "TASK-001")
    _chains_intact(root)
    from deltafuse.core.gates import fold

    for change_id in ("CHG-002", "CHG-003"):
        assert fold(root / "docs" / "changes" / change_id).chain_errors == []

    # 3.4 П2: on to the archive. A Green does not go stale (3.4 П3): each gate's whole suite is the Core's
    # run on the merged tree, in the `done` that records the gate.
    change_a, change_b = (root / "docs" / "changes" / cid for cid in ("CHG-002", "CHG-003"))
    for change in (change_a, change_b):
        cli("done", change)  # the implemented gate, judged by its own write set
    for change in (change_a, change_b):
        put(root, f"{change.relative_to(root).as_posix()}/verification.md",
            "# Change Verification\n\n- Outcome: `converged`\n")
        cli("done", change)  # the converged gate: to the archive
    assert not change_a.exists() and not change_b.exists()
    archived = {cid for cid, folder in _archived(root).items() if "archive" in folder.parts}
    assert {"CHG-002", "CHG-003"} <= archived, archived
    _chains_intact(root)
    _hooked(root, "both archived")
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data
    clone = tmp_path / "clone-archived"
    subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "-q", str(root), str(clone)], check=True,
                   capture_output=True, env=env())
    git(clone, "config", "core.autocrlf", "true")
    _chains_intact(clone)
    code, data = leash(clone, "--base", base, "--head", "HEAD")
    assert code == 0 and data["violations"] == [], data


def test_a_merge_with_a_conflict_in_a_shared_file_is_judged_from_the_newest_merge_base(tmp_path: Path):
    """Both Changes name `pom.xml` (in the code roots, the human's setting) and both change it: the
    merge conflicts there, and the hook judges the resolution's commit from the newest merge-base
    (MERGE_HEAD), with both Changes' write sets."""
    root = tmp_path / "p"
    set_roots = ["src/**", "tests/**", "pom.xml"]
    base = _base(root)
    set_workflow(root, code_roots=set_roots)
    put(root, "pom.xml", "<project>\n  <version>1</version>\n</project>\n")
    commit(root, "the human: pom.xml is product code")
    base = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "-b", "b")
    change_b = _to_declared(root, "CHG-003", "beta", extra=("pom.xml",))
    put(root, "pom.xml", "<project>\n  <version>beta</version>\n</project>\n")
    _hooked(root, "CHG-003 in Implement, pom.xml changed")
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-q", "-b", "a")
    change_a = _to_declared(root, "CHG-002", "alpha", extra=("pom.xml",))
    put(root, "pom.xml", "<project>\n  <version>alpha</version>\n</project>\n")
    _hooked(root, "CHG-002 in Implement, pom.xml changed")
    merged = git(root, "merge", "--no-edit", "b", check=False)
    assert merged.returncode != 0 and "pom.xml" in merged.stdout + merged.stderr, merged.stdout + merged.stderr
    put(root, "pom.xml", "<project>\n  <version>alpha+beta</version>\n</project>\n")
    _hooked(root, "the merge, the conflict resolved")
    code, data = leash(root, "--base", base, "--head", git(root, "rev-parse", "HEAD").stdout.strip())
    assert code == 0 and data["violations"] == [], data
    assert {"CHG-002", "CHG-003"} <= set(data["changes"]), data
    _chains_intact(root)


def test_decompose_warns_of_a_path_another_live_change_names(tmp_path: Path):
    """Owner's decision 4: a warning at `decomposed`, not a refusal."""
    root = tmp_path / "p"
    _base(root)
    set_workflow(root, code_roots=["src/**", "tests/**", "pom.xml"])
    put(root, "pom.xml", "<project/>\n")
    commit(root, "pom.xml is product code")
    _to_declared(root, "CHG-003", "beta", extra=("pom.xml",))
    change = _to_declared(root, "CHG-002", "alpha", extra=("pom.xml",))
    decomposed = [r for r in receipts.records(change) if r["kind"] == "gate" and r["act"]["gate"] == "decomposed"]
    assert decomposed[-1]["act"]["write_set_overlaps"] == {"CHG-003": ["pom.xml"]}, decomposed[-1]["act"]


def test_a_lagging_changes_red_is_expected_in_the_other_changes_suite(tmp_path: Path):
    """3.4 П2+П3: two live Changes in one tree, CHG-003 only Red, CHG-002 Green. The whole suite of
    CHG-002 (its baseline, its `implemented` and `converged` runs) sees CHG-003's frozen Red failing:
    expected, not a regression ("чужой Red ожидаем", П3 section 6), so CHG-002 goes to the archive while
    CHG-003 is still in Implement - which then follows it."""
    root = tmp_path / "p"
    _base(root)
    lagging = _to_declared(root, "CHG-003", "beta")  # its Red test fails until src/beta.py exists
    change = _to_declared(root, "CHG-002", "alpha")
    base = next(s for s in _suites(change) if s["role"] == "baseline")
    assert base["expected"] == ["tests.test_beta::test_beta"] and base["unexpected"] == [], base
    archived = _to_archive(root, change, "alpha")
    runs = [s for s in _suites(archived) if s["role"] == "run"]
    assert runs and all(s["expected"] == ["tests.test_beta::test_beta"] and s["unexpected"] == [] for s in runs), runs
    from deltafuse.core.gates import fold

    assert fold(lagging).last_gate == "declared"
    _to_archive(root, lagging, "beta")
    assert {"CHG-002", "CHG-003"} <= {cid for cid, d in _archived(root).items() if "archive" in d.parts}
    _chains_intact(root)


def _suites(change: Path) -> list[dict]:
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((change / "evidence" / "suite").glob("*.yaml"))]


def test_one_change_number_on_two_branches_is_a_real_git_conflict(tmp_path: Path):
    root = tmp_path / "p"
    _base(root)
    git(root, "checkout", "-q", "-b", "b")
    _new(root, "CHG-005", "beta")
    _hooked(root, "CHG-005 on b")
    git(root, "checkout", "-q", "main")
    shutil.rmtree(root / "docs" / "changes" / "CHG-005", ignore_errors=True)  # empty folders git leaves
    git(root, "checkout", "-q", "-b", "a")
    _new(root, "CHG-005", "alpha")
    _hooked(root, "CHG-005 on a")
    merged = git(root, "merge", "--no-edit", "b", check=False)
    assert merged.returncode != 0 and "CONFLICT" in merged.stdout + merged.stderr
