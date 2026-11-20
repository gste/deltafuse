"""Unit tests for deterministic YAML/frontmatter codec (AW-04)."""

import pytest
from deltafuse.core.artifact_codec import (
    strict_encode_yaml,
)
from deltafuse.core.artifact_reader import strict_parse_yaml


def test_quoted_scalar_strings_preserved_in_roundtrip():
    data = {
        "yes_str": "yes",
        "no_str": "no",
        "true_str": "true",
        "false_str": "false",
        "date_str": "2026-09-18",
        "zero_str": "01234",
        "null_str": "null",
        "actual_bool": True,
        "actual_null": None,
        "actual_int": 42,
    }
    encoded = strict_encode_yaml(data, kind="task")
    parsed = strict_parse_yaml(encoded)
    assert parsed["yes_str"] == "yes"
    assert parsed["no_str"] == "no"
    assert parsed["true_str"] == "true"
    assert parsed["false_str"] == "false"
    assert parsed["date_str"] == "2026-09-18"
    assert parsed["zero_str"] == "01234"
    assert parsed["null_str"] == "null"
    assert parsed["actual_bool"] is True
    assert parsed["actual_null"] is None
    assert parsed["actual_int"] == 42


def test_canonical_key_ordering():
    data = {
        "context_budget": {"max_tokens": 16000, "max_files": 24},
        "id": "TASK-001",
        "title": "Add auth handler",
        "status": "pending",
        "change": "CHG-001",
        "slice": "SLICE-01",
        "kind": "feature",
    }
    encoded = strict_encode_yaml(data, kind="task")
    lines = [line.split(":")[0].strip() for line in encoded.splitlines() if ":" in line and not line.startswith(" ")]
    # 3.4 П10: a Worker kind's order is its fields' order in core/model.py; other keys follow, sorted
    assert lines == ["id", "change", "slice", "title", "kind", "context_budget", "status"]


def test_multiline_string_formatting():
    data = {"summary": "Line 1\nLine 2\nLine 3\n"}
    encoded = strict_encode_yaml(data, kind="task")
    assert "|" in encoded
    parsed = strict_parse_yaml(encoded)
    assert parsed["summary"] == "Line 1\nLine 2\nLine 3\n"


def test_list_order_preservation():
    data = {"spec_refs": ["REQ-03", "REQ-01", "REQ-02"]}
    encoded = strict_encode_yaml(data, kind="task")
    parsed = strict_parse_yaml(encoded)
    assert parsed["spec_refs"] == ["REQ-03", "REQ-01", "REQ-02"]


def test_the_writer_writes_frontmatter_then_the_body():
    from deltafuse.core.model import KINDS
    from deltafuse.core.writer import serialize

    meta = {"id": "TASK-001", "change": "CHG-001", "slice": "SLICE-01", "kind": "feature"}
    out = serialize(KINDS["task"], meta, "## Heading\n\nBody paragraph 1.\n\n\n")
    assert out.startswith("---\nid: TASK-001\n") and out.endswith("---\n\n## Heading\n\nBody paragraph 1.\n")
