"""Audit 2026-11-17 (df-leash), the Writer: FW-9 (a kind writes only its own file), FW-14 (a second
create of an existing identity is a refusal, not a traceback), FW-16 (the contract's own example)."""

from __future__ import annotations

import hashlib
import json

import pytest

from tests.fixtures.leash_walk import (  # noqa: F401 - fixtures
    CHANGE, TASK_FIELDS, cli, leash, product_at, walk, write,
)


# --- FW-9 -------------------------------------------------------------------------------

MISPLACED = [
    ("routing", {"target": "coverage.yaml", "fields": {"claims": {}}}, "coverage.yaml"),
    ("routing", {"target": "change.yaml", "fields": {"claims": {}}}, "change.yaml"),
    ("change", {"target": "routing.yaml", "fields": {"route": "docs"}}, "routing.yaml"),
    ("change", {"target": "coverage.yaml", "fields": {"route": "docs"}}, "coverage.yaml"),
    ("slice", {"target": "tasks/TASK-001.md", "fields": {}, "body": "replaced"}, "tasks/TASK-001.md"),
    ("task", {"target": "slices/system.core.md", "fields": {}, "body": "replaced"}, "slices/system.core.md"),
    ("routing", {"target": "evidence/red/TASK-001.yaml", "fields": {"claims": {}}}, "evidence/red/TASK-001.yaml"),
    ("spec-delta", {"target": "verification.md", "fields": {}, "body": "x"}, "verification.md"),
]


@pytest.mark.parametrize("kind,envelope,victim", MISPLACED, ids=[f"{k}->{v}" for k, _, v in MISPLACED])
def test_a_kind_does_not_write_another_kinds_file(product_at, kind, envelope, victim):
    """FW-9: `--kind routing` with `target: coverage.yaml` replaced the Core-only coverage.yaml
    with a routing mapping; the leash passed it (a Writer receipt vouched for it)."""
    root, change = product_at("declared")
    path = change / victim
    before = path.read_bytes() if path.exists() else None
    code, out = write(root, kind, envelope, check=False)
    assert code != 0, out
    assert (path.read_bytes() if path.exists() else None) == before, f"{victim} was rewritten"



def test_each_kind_still_writes_its_own_file(product_at):
    root, change = product_at("specified")
    write(root, "task", {"identity": "TASK-001", "fields": TASK_FIELDS, "body": "b"})
    write(root, "task", {"identity": "TASK-001", "fields": {}, "body": "by identity"})
    # 3.4 П10: a slice is Analyze's; past `analyzed` its own file is refused too (the owner step).
    code, out = write(root, "slice", {"identity": "system.core", "fields": {}, "body": "new body"}, check=False)
    assert code != 0 and "Analyze closes" in out, out
    write(root, "change", {"fields": {"route": "code"}})
    assert "by identity" in (change / "tasks" / "TASK-001.md").read_text(encoding="utf-8")


# --- FW-14 ------------------------------------------------------------------------------


def test_a_second_create_under_another_file_name_is_refused_cleanly(product_at):
    """FW-14: `identity: TASK-001` with `target: tasks/TASK-001-banner.md` went to create TASK-001 again.
    3.4 П10: the Worker names no path; the target is refused and nothing is written."""
    root, change = product_at("specified")
    write(root, "task", {"identity": "TASK-001", "fields": TASK_FIELDS, "body": "x"})
    task = change / "tasks" / "TASK-001.md"
    before = task.read_bytes()
    code, out = write(root, "task", {"identity": "TASK-001", "target": "tasks/TASK-001-banner.md",
                                      "fields": TASK_FIELDS, "body": "y"}, check=False)
    assert code == 1 and "Traceback" not in out and "/target" in out, out
    assert task.read_bytes() == before and not (change / "tasks" / "TASK-001-banner.md").exists()
    write(root, "task", {"identity": "TASK-002", "fields": {**TASK_FIELDS, "title": "next"}, "body": "x"})


# --- FW-16 ------------------------------------------------------------------------------

def test_the_contracts_title_example_works(product_at):
    """FW-16: docs/contracts/artifact-writer.md shows `set /title` on a task; the Writer refused it."""
    root, change = product_at("specified")  # Decompose: the step that writes tasks
    write(root, "task", {"identity": "TASK-001", "fields": TASK_FIELDS,
                         "body": "Print the banner. Oracle: tests/test_banner.py."})
    code, out = write(root, "task", {"identity": "TASK-001", "fields": {"title": "Updated Auth Title"}}, check=False)
    assert code == 0, out
    text = (change / "tasks" / "TASK-001.md").read_text(encoding="utf-8")
    assert "title: Updated Auth Title" in text and "Print the banner. Oracle" in text, text  # 3.4 П10: a field
    code, data = leash(root)
    assert data["violations"] == [], data
