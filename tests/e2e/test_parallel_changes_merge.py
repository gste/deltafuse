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

RUN = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
CATALOG = {"schema_version": 3, "domains": {"system": {"summary": "Core system", "capabilities": {
    name: {"summary": f"Part {name}", "spec": [f"docs/spec/{name}.md"], "code_roots": ["src"]}
    for name in ("alpha", "beta", "gamma")}}}}


def _base(root: Path) -> str:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    install(target_dir=root, framework_root=REPO_ROOT)
    set_workflow(root, leash="enforce")
    install(target_dir=root, framework_root=REPO_ROOT)  # the enforce hook
    for name in ("alpha", "beta", "gamma"):
        put(root, f"docs/spec/{name}.md", f"# {name}\n\n## REQ-01\n\nThe system MUST have {name}.\n")
    put(root, "docs/spec/_capabilities.yaml", yaml.safe_dump(CATALOG, sort_keys=False))
    put(root, "src/existing.py", "X = 1\n")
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
    cli("advance", change, "--gate", "intake")
    return change


def _to_declared(root: Path, change_id: str, part: str, *, label=None) -> Path:
    """Intake .. declaring; ``label(stage)`` commits a stage when given (intermediate commits)."""
    step = label or (lambda stage: None)
    change = _new(root, change_id, part)
    step("intake")
    write(root, "routing", {"identity": "routing", "fields": {"route": "code", "claims": {
        "CR-001": {"summary": part, "primary_capability": f"system.{part}", "related_capabilities": [],
                   "policies": [], "confidence": "high"}}}}, change=change)
    write(root, "slice", {"identity": "SLICE-01", "fields": {
        "title": part, "primary_capability": f"system.{part}", "claims": ["CR-001"],
        "spec_refs": [f"docs/spec/{part}.md"]}, "body": f"Offer {part}."}, change=change)
    cli("advance", change, "--gate", "analyzed")
    step("analyzed")
    spec = root / "docs" / "spec" / f"{part}.md"
    spec.write_text(spec.read_text(encoding="utf-8") + f"\n## REQ-02\n\nTHE SYSTEM SHALL offer {part}.\n",
                    encoding="utf-8")
    write(root, "spec-delta", {"identity": "spec-delta", "fields": {
        "slices": ["SLICE-01"], "added": [f"docs/spec/{part}.md#REQ-02"], "modified": [], "removed": []},
        "body": f"## SLICE-01\n\nAdds REQ-02 of {part}."}, change=change)
    cli("state", change, "--slice", "SLICE-01", "--status", "specified")
    cli("state", change, "--change", "--status", "specification-proposed")
    cli("decide", change, "--spec", "--status", "accepted")
    step("specified")
    write(root, "task", {"identity": "TASK-001", "fields": {
        "slice": "SLICE-01", "title": f"Offer {part}", "kind": "feature", "depends_on": [],
        "requirement_delta": "added", "spec_refs": [f"docs/spec/{part}.md#REQ-02"], "design_ref": None,
        "allowed_paths": [f"src/{part}.py", f"tests/test_{part}.py"], "forbidden_paths": []},
        "body": f"Offer {part}. Oracle: tests/test_{part}.py."}, change=change)
    cli("advance", change, "--gate", "decomposed")
    step("decomposed")
    put(root, f"tests/test_{part}.py",
        f"from pathlib import Path\n\n\ndef test_{part}():\n"
        f"    assert Path('src/{part}.py').is_file() and 'OFFER' in Path('src/{part}.py').read_text()\n")
    cli("evidence", change, "--phase", "red", "--task", "TASK-001", "--", *RUN, f"tests/test_{part}.py")
    cli("state", change, "--task", "TASK-001", "--status", "declared")
    cli("advance", change, "--gate", "declaring")
    step("declared")
    return change


def _to_archive(root: Path, change: Path, part: str, *, label=None) -> Path:
    step = label or (lambda stage: None)
    put(root, f"src/{part}.py", f"OFFER = '{part}'\n")
    cli("evidence", change, "--phase", "green", "--task", "TASK-001", "--", *RUN, f"tests/test_{part}.py")
    cli("evidence", change, "--phase", "regression", "--task", "TASK-001", "--", *RUN, "tests")
    cli("state", change, "--task", "TASK-001", "--status", "implemented")
    cli("advance", change, "--gate", "implemented")
    step("implemented")
    put(root, f"{change.relative_to(root).as_posix()}/verification.md", "# Change Verification\n\n- Outcome: `converged`\n")
    cli("evidence", change, "--phase", "verification", "--", *RUN, "tests")
    cli("state", change, "--task", "TASK-001", "--status", "verified")
    cli("advance", change, "--gate", "converged")
    code, out = cli("archive", change)
    return Path(out.strip().rsplit(" to ", 1)[-1]) if " to " in out else next(
        (root / "docs" / "archive" / "changes").glob(f"*-{change.name}"))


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
    assert yaml.safe_load((change / "change.yaml").read_text(encoding="utf-8"))["status"] == "analyzing"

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
    # records its Green on the merged tree. (Running both to the archive in one tree needs П2's
    # write set per Change and П3's sibling Red as an expected failure: `advance` judges the whole
    # dirty tree against one Change, and each regression runs the other's Red.)
    code, out = cli("next", root, "--json", check=False)
    answer = json.loads(out[out.index("{"):out.rindex("}") + 1])
    assert code == 0 and (answer["change"], answer["step"]) == ("CHG-002", "implement"), out
    assert {"change": "CHG-003", "requirement": "implemented.green", "owner": "worker"} in answer["waiting"], out
    for change_id, part in (("CHG-002", "alpha"), ("CHG-003", "beta")):
        put(root, f"src/{part}.py", f"OFFER = '{part}'\n")
        change = root / "docs" / "changes" / change_id
        cli("evidence", change, "--phase", "green", "--task", "TASK-001", "--", *RUN, f"tests/test_{part}.py")
    _chains_intact(root)
    from deltafuse.core.transitions import receipt_chain_errors

    for change_id in ("CHG-002", "CHG-003"):
        assert receipt_chain_errors(root, root / "docs" / "changes" / change_id) == []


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
