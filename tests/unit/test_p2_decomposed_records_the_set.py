"""3.4 П2, step 2: the `decomposed` gate records the write set; the manifest holds its files outside
the code roots, and the declared copies restore them (П1 leftover)."""

from __future__ import annotations

from pathlib import Path

import yaml

from deltafuse.core import manifest, receipts, writeset
from deltafuse.core.task_snapshot import declaring_snapshot, record_declaring_snapshot
from tests.fixtures.leash_walk import CHANGE, product_at, walk  # noqa: F401 - fixtures


def _decomposed(change: Path) -> dict:
    rows = [r for r in receipts.records(change) if r.get("kind") == "gate"]
    return next(r for r in rows if (r.get("act") or {}).get("gate") == "decomposed")


def test_the_decomposed_record_holds_the_set(product_at):
    root, change = product_at("decomposed")
    ws = _decomposed(change)["act"]["write_set"]
    assert ws["paths"] == ["src/app.py", "tests/test_banner.py"]
    assert ws["spec"] == ["docs/spec/core.md"]  # what Specify changed
    assert ws["unowned"] == []
    assert ws["digest"] == writeset.digest_of(ws)
    assert writeset.standing_of(change) == ws


def test_a_task_edited_after_the_gate_changes_nothing(product_at):
    root, change = product_at("decomposed")
    before = writeset.standing_of(change)
    task = change / "tasks" / "TASK-001.md"
    text = task.read_text(encoding="utf-8")
    task.write_text(text.replace("- src/app.py", "- src/app.py\n- src/**"), encoding="utf-8")
    assert "src/**" in task.read_text(encoding="utf-8")
    assert writeset.standing_of(change) == before
    assert not writeset.covers(before, "src/other.py", product_root=root)


def _with_pom(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "p"
    (root / ".deltafuse").mkdir(parents=True)
    (root / ".deltafuse" / "config.yaml").write_text("schema_version: 3\nworkflow: {}\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("A = 1\n", encoding="utf-8")
    (root / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    change = root / "docs" / "changes" / "CHG-721"
    (change / "tasks").mkdir(parents=True)
    (change / "change.yaml").write_text("id: CHG-721\n", encoding="utf-8")
    meta = {"id": "TASK-001", "slice": "SLICE-01", "allowed_paths": ["src/app.py", "pom.xml"], "forbidden_paths": []}
    (change / "tasks" / "TASK-001.md").write_text("---\n" + yaml.safe_dump(meta) + "---\n", encoding="utf-8")
    return root, change


def test_the_manifest_holds_the_sets_files_outside_the_code_roots(tmp_path: Path):
    root, change = _with_pom(tmp_path)
    assert "pom.xml" not in manifest.compute(root, change, ("code",))["code"]  # no set recorded yet
    ws = writeset.compute(change, held={})
    assert ws["unowned"] == ["pom.xml", "src/app.py"]  # the catalog names no code roots
    tree = manifest.record_tree(root, change, write_set=ws)
    assert "pom.xml" in manifest.load(change, tree["code"])
    receipts.append(change, change="CHG-721", kind="gate", act={"gate": "decomposed", "write_set": ws}, tree=tree)
    assert "pom.xml" in manifest.compute(root, change, ("code",))["code"]
    assert manifest.section_of(root, "pom.xml", change) == "code"
    assert manifest.section_of(root, "pom.xml") is None
    assert manifest.base_revision(root, change) != manifest.base_revision(root)


def test_the_declared_copy_restores_a_file_outside_the_code_roots(tmp_path: Path):
    root, change = _with_pom(tmp_path)
    ws = writeset.compute(change, held={})
    receipts.append(change, change="CHG-721", kind="gate", act={"gate": "decomposed", "write_set": ws},
                    tree=manifest.record_tree(root, change, write_set=ws))
    copies = record_declaring_snapshot(root, change)
    receipts.append(change, change="CHG-721", kind="gate", act={"gate": "declared", "copied": ["pom.xml"]},
                    paths=copies, tree=manifest.record_tree(root, change))
    snapshot = declaring_snapshot(change)
    assert snapshot["pom.xml"] == receipts.file_digest(root / "pom.xml")
