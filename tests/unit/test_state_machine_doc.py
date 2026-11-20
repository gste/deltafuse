"""docs/state-machine.md shows the gate table the code defines (3.4 П9, step 7).

The table is generated from core/gates.py: one definition. A change of the table regenerates the
documents with `DELTAFUSE_UPDATE_DOCS=1`; review the diff - it is the change in what each gate asks.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from deltafuse.core.gates import render_table_markdown

BEGIN, END = "<!-- generated: gate table -->", "<!-- /generated -->"


@pytest.mark.parametrize("name", ["state-machine.md", "state-machine.ru.md"])
def test_the_state_machine_document_is_the_gate_table(repo_root: Path, name: str):
    path = repo_root / "docs" / name
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert text.count(BEGIN) == 1 and text.count(END) == 1, name
    head, rest = text.split(BEGIN, 1)
    body, tail = rest.split(END, 1)
    want = "\n" + render_table_markdown()
    if os.environ.get("DELTAFUSE_UPDATE_DOCS") == "1" and body != want:
        path.write_text(head + BEGIN + want + END + tail, encoding="utf-8", newline="\n")
        body = want
    assert body == want, f"{name}: the gate table differs from core/gates.py; regenerate with DELTAFUSE_UPDATE_DOCS=1"


def test_the_documents_name_no_lifecycle_status(repo_root: Path):
    for name in ("state-machine.md", "state-machine.ru.md"):
        text = (repo_root / "docs" / name).read_text(encoding="utf-8")
        for removed in ("specification-proposed", "deltafuse advance", "deltafuse state", "check-gate"):
            assert removed not in text, (name, removed)
