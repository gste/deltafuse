"""E2E: the Worker's path after roadmap items 1 and 4, from intake to converged.

Every structural artifact is written by `deltafuse artifact write`, every record
by the Core (`done`, `decide`), and after each step the leash judges the diff since the last
commit - exactly what the qualification runner does between Worker steps. The
builder fixture writes frontmatter by hand and skips real gates; this walk does
neither, so a dead end on the Writer path shows here before a paid run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from deltafuse.cli import main
from deltafuse.core.installer import install
from deltafuse.core.protocol import next_payload
from tests.fixtures.git import git

CHANGE = "CHG-701-writer-walk"


def _cli(capsys, *argv: str) -> str:
    code = main(list(argv))
    out, err = capsys.readouterr()
    assert code == 0, f"deltafuse {' '.join(argv)} exited {code}:\n{out}\n{err}"
    return out


def _step_done(root: Path, capsys, label: str) -> None:
    """The runner's check between steps: leash on the step's diff, then commit."""
    code = main(["leash", str(root), "--json"])
    out, err = capsys.readouterr()
    data = json.loads(out if out.strip() else err)
    assert data["violations"] == [], f"{label}: {data['violations']}"
    assert code == 0, label
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", label)


def _write(capsys, tmp: Path, change: Path, kind: str, envelope: dict) -> None:
    source = tmp / f"{kind}.json"
    source.write_text(json.dumps(envelope), encoding="utf-8")
    _cli(capsys, "artifact", "write", "--kind", kind, "--change", str(change), "--input", str(source))


def _selected(root: Path) -> dict:
    """`deltafuse next --json` for the product (schema 2)."""
    return next_payload(root)[0]


def test_the_writer_path_reaches_converged_with_a_clean_leash(tmp_path: Path, repo_root: Path, capsys):
    root = tmp_path / "product"
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    install(target_dir=root, framework_root=repo_root)
    (root / "docs" / "spec").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "spec" / "core.md").write_text("# Core\n\n## REQ-01\n\nThe system MUST start.\n", encoding="utf-8")
    (root / "docs" / "spec" / "_capabilities.yaml").write_text(yaml.safe_dump({
        "schema_version": 3,
        "domains": {"system": {"summary": "Core system", "capabilities": {
            "core": {"summary": "Core capability", "spec": ["docs/spec/core.md"], "code_roots": ["src"]},
        }}},
    }, sort_keys=False), encoding="utf-8")
    from tests.fixtures.evidence_kit import pytest_templates

    config = root / ".deltafuse" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["workflow"]["tests"] = pytest_templates("tests")  # the Core runs the tests itself (3.4 П3)
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_start.py").write_text("def test_start():\n    assert True\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "baseline")
    change = root / "docs" / "changes" / CHANGE

    # Intake: the Core scaffolds, the Worker writes the request's prose.
    _cli(capsys, "new", str(root), CHANGE, "--title", "Writer walk")
    request = change / "request.md"
    request.write_text(
        request.read_text(encoding="utf-8")
        + "\nStart the system with a banner.\n\n## Provenance\n\nTest.\n\n## Claims\n\n"
        "- CR-001 (expectation): the system prints a banner on start.\n",
        encoding="utf-8",
    )
    assert _selected(root)["requirement"]["id"] == "intake.done"
    _cli(capsys, "done", str(change))
    _step_done(root, capsys, "intake")

    # Analyze: routing, one slice, coverage by the Core.
    assert _selected(root)["skill"] == "analyze"
    _write(capsys, inputs, change, "routing", {"identity": "routing", "fields": {"route": "code", "claims": {
        "CR-001": {"summary": "Banner on start", "primary_capability": "system.core",
                   "related_capabilities": [], "policies": [], "confidence": "high"},
    }}})
    _step_done(root, capsys, "analyze routing")
    _write(capsys, inputs, change, "slice", {"identity": "SLICE-01", "fields": {
        "title": "Banner", "primary_capability": "system.core", "claims": ["CR-001"],
        "spec_refs": ["docs/spec/core.md"],
    }, "body": "Print a banner on start. Unchanged: start-up itself."})
    _step_done(root, capsys, "analyze slice")
    # No `deltafuse coverage`: the gate judges the coverage the Core can derive
    # and `done` writes it when it records the gate (roadmap item 4, box A).
    _cli(capsys, "done", str(change))
    _step_done(root, capsys, "analyze coverage")

    # Specify: live spec, the slice's delta, the Core's statuses, the human's click.
    assert _selected(root)["skill"] == "specify"
    spec = root / "docs" / "spec" / "core.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nWHEN the system starts THE SYSTEM SHALL print a banner.\n", encoding="utf-8")
    _write(capsys, inputs, change, "spec-delta", {"identity": "spec-delta", "fields": {
        "slices": ["SLICE-01"], "added": ["docs/spec/core.md#REQ-02"], "modified": [], "removed": [],
    }, "body": "## SLICE-01\n\nAdds REQ-02: a banner on start."})
    _cli(capsys, "done", str(change))  # SLICE-01 specified; the specification waits for the human
    assert _selected(root)["halt"]["kind"] == "spec"
    _step_done(root, capsys, "specify slice")
    _cli(capsys, "decide", str(change), "--spec", "--status", "accepted")
    _step_done(root, capsys, "human gate")

    # Decompose: one task through the Writer, the gate closed by the Core.
    assert _selected(root)["skill"] == "decompose"
    _write(capsys, inputs, change, "task", {"identity": "TASK-001", "fields": {
        "slice": "SLICE-01", "title": "Print the banner", "kind": "feature", "depends_on": [],
        "requirement_delta": "added", "spec_refs": ["docs/spec/core.md#REQ-02"], "design_ref": None,
        "allowed_paths": ["src/app.py", "tests/test_banner.py"], "forbidden_paths": [],
    }, "body": "Print the banner. Oracle: tests/test_banner.py."})
    _cli(capsys, "done", str(change))
    _step_done(root, capsys, "decompose")

    # Declare: the Red oracle; no --changed-path, the Core records the set.
    selected = _selected(root)
    assert (selected["skill"], selected["requirement"]["unit"]) == ("declare", "TASK-001")
    oracle = root / "tests" / "test_banner.py"
    oracle.parent.mkdir(parents=True, exist_ok=True)
    oracle.write_text(
        "from pathlib import Path\n\n\ndef test_banner():\n"
        "    assert 'BANNER' in Path('src/app.py').read_text(encoding='utf-8') if Path('src/app.py').is_file() else False, 'no banner'\n",
        encoding="utf-8",
    )
    _cli(capsys, "evidence", str(change), "--phase", "red", "--task", "TASK-001")
    red = yaml.safe_load((change / "evidence" / "red" / "TASK-001.yaml").read_text(encoding="utf-8"))
    assert red["test_files"] == ["tests/test_banner.py"] and red["red"] == "authentic"
    _cli(capsys, "done", str(change))
    _step_done(root, capsys, "declare")

    # Implement: the code, Green and Regression, the gate.
    assert _selected(root)["skill"] == "implement"
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("BANNER = 'hello'\n", encoding="utf-8")
    _cli(capsys, "evidence", str(change), "--phase", "green", "--task", "TASK-001")
    _cli(capsys, "done", str(change))  # the Core runs the whole suite on this tree, then records the gate
    _step_done(root, capsys, "implement")

    # Verify: the report, the Change-level run; coverage is the Core's.
    assert _selected(root)["skill"] == "verify"
    (change / "verification.md").write_text(
        "# Change Verification\n\n- Outcome: `converged`\n", encoding="utf-8"
    )
    _cli(capsys, "done", str(change))  # the converged gate, then the archive (3.4 П9)
    assert not change.exists()
    [archived] = (root / "docs" / "archive" / "changes").glob(f"*-{CHANGE}")
    from deltafuse.core.receipts import records

    [converged] = [r for r in records(archived) if r["kind"] == "gate" and r["act"]["gate"] == "converged"]
    ownership = converged["act"]["ownership"]  # 3.4 П3: it was in the verification record
    assert ownership["measurable"] is True and ownership["unrouted"] == {}, ownership
    claim = yaml.safe_load((archived / "coverage.yaml").read_text(encoding="utf-8"))["claims"]["CR-001"]
    assert claim["evidence"]["green"] == "evidence/green/TASK-001.yaml"
    _step_done(root, capsys, "verify")
