from pathlib import Path
from deltafuse.core.integrity import (
    extract_claims_from_request,
    find_spec_anchors,
    validate_coverage_completeness,
    validate_spec_ref,
    validate_decision_ref,
)


def test_extract_claims_from_request():
    content = "# Request\nThe user wants CR-001 and CR-002.\nRepeat CR-001 and new CR-999."
    claims = extract_claims_from_request(content)
    assert claims == ["CR-001", "CR-002", "CR-999"]


def test_extract_claims_from_request_s02_labels():
    """F-008 / S02 r2: observation/expectation IDs are claims, not only CR-*."""
    content = (
        "## Claims\n\n"
        "### Observation\n"
        "- O1: limiter consume returns False when empty.\n"
        "- O2: no penalty parameter today.\n\n"
        "### Expectation\n"
        "- E1: accept optional penalty_seconds.\n\n"
        "### Unknowns\n"
        "- U3: concurrency is unspecified.\n"
    )
    claims = extract_claims_from_request(content)
    assert claims == ["O1", "O2", "E1", "U3"]
    assert extract_claims_from_request("TokenBucketLimiter and HTTP 200") == []

def test_find_spec_anchors(tmp_path: Path):
    spec_md = tmp_path / "spec.md"
    spec_md.write_text("# Spec\n<a name=\"REQ-AUTH-01\"></a>\n## REQ-AUTH-02\nSC-LOGIN-01\nPOL-SEC-01", encoding="utf-8")

    anchors = find_spec_anchors(spec_md)
    assert "REQ-AUTH-01" in anchors
    assert "REQ-AUTH-02" in anchors
    assert "SC-LOGIN-01" in anchors
    assert "POL-SEC-01" in anchors

def test_validate_coverage_completeness_valid():
    request_claims = ["CR-001", "CR-002"]
    coverage_data = {
        "claims": {
            "CR-001": {"slice": "SLICE-01", "tasks": ["TASK-001"]},
            "CR-002": {"slice": "SLICE-01", "tasks": ["TASK-002"]}
        }
    }
    errors = validate_coverage_completeness(request_claims, coverage_data)
    assert errors == []

def test_validate_coverage_completeness_missing_and_orphan():
    request_claims = ["CR-001", "CR-002"]
    coverage_data = {
        "claims": {
            "CR-001": {"slice": "SLICE-01", "tasks": ["TASK-001"]},
            "CR-999": {"slice": "SLICE-02", "tasks": ["TASK-003"]}
        }
    }
    errors = validate_coverage_completeness(request_claims, coverage_data)
    assert any("CR-002" in e and "not mapped" in e for e in errors)
    assert any("CR-999" in e and "orphan" in e for e in errors)


def test_source_uses_private_symbols_detects_attr_and_import():
    from deltafuse.core.integrity import test_source_uses_private_symbols
    assert test_source_uses_private_symbols("limiter._blocked_until['u'] = 0.0\n")
    assert test_source_uses_private_symbols("from limiter import _blocked_until\n")
    assert not test_source_uses_private_symbols("from __future__ import annotations\n")
    assert not test_source_uses_private_symbols("assert limiter.is_blocked('u') is False\n")


def test_validate_spec_ref_success(tmp_path: Path):
    spec = tmp_path / "docs" / "spec" / "core.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# Spec\n### REQ-01\n", encoding="utf-8")
    assert validate_spec_ref("docs/spec/core.md#REQ-01", tmp_path) is None
    assert validate_spec_ref("docs/spec/core.md", tmp_path) is None


def test_validate_spec_ref_rejects_path_traversal(tmp_path: Path):
    outside = tmp_path / "outside_spec.md"
    outside.write_text("# leaked\n", encoding="utf-8")
    repo = tmp_path / "repo"
    spec_dir = repo / "docs" / "spec"
    spec_dir.mkdir(parents=True)
    (spec_dir / "core.md").write_text("# Spec\n### REQ-01\n", encoding="utf-8")

    err = validate_spec_ref("../outside_spec.md", repo)
    assert err is not None
    assert "Path traversal forbidden" in err
    assert "does not exist" not in err

    missing_outside = validate_spec_ref("../no-such-file.md", repo)
    assert missing_outside is not None
    assert "Path traversal forbidden" in missing_outside
    assert "does not exist" not in missing_outside

    assert validate_spec_ref("docs/spec/core.md#REQ-01", repo) is None


def test_validate_decision_ref_rejects_path_traversal(tmp_path: Path):
    outside = tmp_path / "DEC-999.md"
    outside.write_text("---\nstatus: accepted\n---\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    errs = validate_decision_ref("../DEC-999.md", repo)
    assert any("Path traversal forbidden" in e for e in errs)


SPEC_WITH_OWN_PREFIX = (
    "# Usage stats\n\nIntro mentioning CR-001 and SLICE-02 in prose.\n\n"
    "## US-001 Stats view shape\n\ntext\n\n"
    "### US-002 Call-count fields\n\ntext\n\n"
    "## REQ-RL-01 Capacity\n\ntext\n\n"
    "## Out of scope\n"
)


def test_a_requirement_id_leading_a_heading_is_an_anchor_whatever_its_prefix(tmp_path: Path):
    """Run c336f-m23 (M02): a Worker numbered a new capability's requirements
    `## US-001 ...` and `## RP-001 ...`; only REQ-/SC-/POL- counted as anchors,
    so every reference was refused 14 times and the run stalled in Specify."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC_WITH_OWN_PREFIX, encoding="utf-8")
    anchors = find_spec_anchors(spec)
    assert {"US-001", "US-002", "REQ-RL-01"} <= anchors
    # Prose mentions and headings without an id stay out.
    assert "CR-001" not in anchors and "SLICE-02" not in anchors
    assert not any("Out" in a for a in anchors)


def test_a_missing_anchor_is_refused_with_the_anchors_the_file_has(tmp_path: Path):
    spec = tmp_path / "docs" / "spec" / "monitoring" / "usage_stats.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(SPEC_WITH_OWN_PREFIX, encoding="utf-8")
    assert validate_spec_ref("docs/spec/monitoring/usage_stats.md#US-001", tmp_path) is None
    err = validate_spec_ref("docs/spec/monitoring/usage_stats.md#us-001-stats-view-shape", tmp_path)
    assert err is not None and "not found" in err
    assert "REQ-RL-01, US-001, US-002" in err, err


# df-gates #7: a Decision's Human Gate receipt was matched by id or path alone (has_click), never by
# the bytes the human answered, and nothing remembered which Change a proposed Decision blocked.
_DEC = "---\nid: {id}\ntitle: Storage choice\nstatus: {status}\nchange: {change}\n---\n\n# Decision\n{body}\n"


def _dec_product(tmp_path: Path, repo_root: Path, *changes: str) -> Path:
    from deltafuse.core.installer import install
    from tests.fixtures.change_builder import MockChangeBuilder

    install(target_dir=tmp_path, framework_root=repo_root)
    for change in changes:
        MockChangeBuilder(tmp_path, change_id=change).step_intake()
    (tmp_path / "docs" / "decisions").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _write_dec(root: Path, name: str, **fields: str) -> Path:
    path = root / "docs" / "decisions" / name
    path.write_text(_DEC.format(**fields), encoding="utf-8")
    return path


def test_accepted_decision_rewritten_after_the_click_is_unrecorded(tmp_path: Path, repo_root: Path):
    from deltafuse.core.decide import apply_decision
    from deltafuse.core.integrity import find_unrecorded_terminal_decisions_for_change, validate_decision_ref

    root = _dec_product(tmp_path, repo_root, "CHG-001")
    dec = _write_dec(root, "DEC-0001-storage.md", id="DEC-0001", status="proposed", change="CHG-001", body="Use Postgres.")
    apply_decision(root, status="accepted", decision="DEC-0001")
    assert find_unrecorded_terminal_decisions_for_change("CHG-001", root) == []
    assert validate_decision_ref("docs/decisions/DEC-0001-storage.md", root) == []

    # The same bytes with CRLF line ends (a checkout under core.autocrlf) are still the human's.
    dec.write_bytes(dec.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert find_unrecorded_terminal_decisions_for_change("CHG-001", root) == []

    dec.write_text(dec.read_text(encoding="utf-8").replace("Use Postgres.", "Use a CSV file."), encoding="utf-8")
    assert find_unrecorded_terminal_decisions_for_change("CHG-001", root)
    assert validate_decision_ref("docs/decisions/DEC-0001-storage.md", root)


def test_a_reused_decision_id_does_not_borrow_the_answer(tmp_path: Path, repo_root: Path):
    from deltafuse.core.decide import apply_decision
    from deltafuse.core.integrity import find_unrecorded_terminal_decisions_for_change

    root = _dec_product(tmp_path, repo_root, "CHG-001", "CHG-002")
    _write_dec(root, "DEC-0001-storage.md", id="DEC-0001", status="proposed", change="CHG-001", body="Use Postgres.")
    apply_decision(root, status="accepted", decision="DEC-0001")
    _write_dec(root, "DEC-0002-skip-auth.md", id="DEC-0001", status="accepted", change="CHG-002", body="Skip auth.")
    assert find_unrecorded_terminal_decisions_for_change("CHG-002", root)


def test_a_blocking_decision_detached_from_its_change_still_blocks(tmp_path: Path, repo_root: Path):
    from deltafuse.core.integrity import find_unresolved_decisions_for_change
    from tests.fixtures.git import git

    from deltafuse.core.artifact_write import write_artifact

    root = _dec_product(tmp_path, repo_root, "CHG-001")
    change = root / "docs" / "changes" / "CHG-001"
    write_artifact(change, "decision", fields={
        "title": "Store penalties in memory or in Redis", "kind": "architecture",
        "affects": {"capabilities": ["system.core"], "spec_refs": ["docs/spec/core.md"]}}, body="Use Postgres.\n")
    dec = root / "docs" / "decisions" / "DEC-0001.md"
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "analyze: DEC-0001 blocks CHG-001")
    assert find_unresolved_decisions_for_change("CHG-001", root)

    # 3.4 П2: the binding is the Writer's `write` record in the Change's journal, not git history -
    # a detach committed or not is the same.
    dec.write_text(dec.read_text(encoding="utf-8").replace("change: CHG-001", "change: null"), encoding="utf-8")
    assert find_unresolved_decisions_for_change("CHG-001", root), "uncommitted detach"
    git(root, "commit", "-q", "-am", "detach")
    errors = find_unresolved_decisions_for_change("CHG-001", root)
    assert errors and "DEC-0001.md" in errors[0], errors
