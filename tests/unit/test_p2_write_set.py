"""3.4 П2, step 1: a Change's write set and the ownership of its paths (core/writeset.py)."""

from __future__ import annotations

from pathlib import Path

import yaml

from deltafuse.core import writeset

CHANGE = "docs/changes/CHG-720-set"


def _product(tmp_path: Path, *, roots: dict[str, list[str]] | None = None, primary: list[str] = (),
             code_roots: list[str] | None = None) -> Path:
    (tmp_path / ".deltafuse").mkdir()
    workflow = {"code_roots": code_roots} if code_roots else {}
    (tmp_path / ".deltafuse" / "config.yaml").write_text(
        yaml.safe_dump({"schema_version": 3, "workflow": workflow}), encoding="utf-8")
    caps = {name.split(".")[1]: {"summary": name, "spec": [], **({"code_roots": r} if r else {})}
            for name, r in (roots or {}).items()}
    (tmp_path / "docs" / "spec").mkdir(parents=True)
    (tmp_path / "docs" / "spec" / "_capabilities.yaml").write_text(
        yaml.safe_dump({"schema_version": 3, "domains": {"app": {"summary": "App", "capabilities": caps}}}),
        encoding="utf-8")
    change = tmp_path / CHANGE
    (change / "tasks").mkdir(parents=True)
    (change / "change.yaml").write_text("id: CHG-720-set\n", encoding="utf-8")
    claims = {f"CR-00{i + 1}": {"primary_capability": cap, "related_capabilities": []} for i, cap in enumerate(primary)}
    (change / "routing.yaml").write_text(yaml.safe_dump({"change": "CHG-720-set", "claims": claims}), encoding="utf-8")
    return change


def _task(change: Path, tid: str, allowed: list[str], forbidden: list[str] = ()) -> None:
    meta = {"id": tid, "slice": "SLICE-01", "allowed_paths": allowed, "forbidden_paths": list(forbidden)}
    (change / "tasks" / f"{tid}.md").write_text("---\n" + yaml.safe_dump(meta) + "---\n\nTask.\n", encoding="utf-8")


def test_literals_and_globs_with_what_a_task_forbids(tmp_path: Path):
    change = _product(tmp_path)
    _task(change, "TASK-001", ["src/calc/add.py", "src/calc/**", "pom.xml"], ["src/calc/secret.py", "pom.xml"])
    ws = writeset.compute(change)
    assert ws["paths"] == ["src/calc/**", "src/calc/add.py"]  # pom.xml: its own task forbids it
    assert ws["forbidden"] == ["pom.xml", "src/calc/secret.py"]
    assert ws["digest"] == writeset.digest_of(ws)
    root = tmp_path
    assert writeset.covers(ws, "src/calc/add.py", product_root=root)
    assert writeset.covers(ws, "src/calc/sub/mul.py", product_root=root)
    assert not writeset.covers(ws, "src/calc/secret.py", product_root=root)
    assert not writeset.covers(ws, "src/other.py", product_root=root)
    assert writeset.covers(ws, f"{CHANGE}/evidence/red/TASK-001.yaml", product_root=root, homes=[CHANGE])


def test_a_literal_another_task_names_is_not_forbidden(tmp_path: Path):
    change = _product(tmp_path)
    _task(change, "TASK-001", ["src/a.py"], ["src/b.py"])
    _task(change, "TASK-002", ["src/b.py"])
    ws = writeset.compute(change)
    assert ws["forbidden"] == []
    assert writeset.covers(ws, "src/b.py", product_root=tmp_path)


def test_tests_under_a_module_root_are_in_and_its_main_code_is_not(tmp_path: Path):
    change = _product(tmp_path, code_roots=["svc/src/**"])
    _task(change, "TASK-001", ["svc/src/main/java/calc/Add.java"])
    ws = writeset.compute(change)
    assert ws["tests"] == ["svc/src/**"]
    assert writeset.covers(ws, "svc/src/test/java/calc/AddTest.java", product_root=tmp_path)
    assert writeset.covers(ws, "svc/src/main/java/calc/Add.java", product_root=tmp_path)
    assert not writeset.covers(ws, "svc/src/main/java/calc/Sub.java", product_root=tmp_path)
    assert not writeset.covers(ws, "tests/test_x.py", product_root=tmp_path)  # not under a code root


def test_the_spec_part_is_what_specify_changed(tmp_path: Path):
    from deltafuse.core import manifest

    change = _product(tmp_path)
    (tmp_path / "docs" / "spec" / "calc.md").write_text("# Calc\n", encoding="utf-8")
    (tmp_path / "docs" / "spec" / "other.md").write_text("# Other\n", encoding="utf-8")
    intake = manifest.record_tree(tmp_path, change, sections=("spec",), previous={})
    (tmp_path / "docs" / "spec" / "calc.md").write_text("# Calc\n\n## REQ-01\n", encoding="utf-8")
    specified = manifest.record_tree(tmp_path, change, sections=("spec",), previous={})
    held = {"intake": {"tree": intake}, "specified": {"tree": specified, "act": {}}}
    ws = writeset.compute(change, held=held)
    assert ws["spec"] == ["docs/spec/calc.md"]
    assert writeset.covers(ws, "docs/spec/calc.md", product_root=tmp_path)
    assert not writeset.covers(ws, "docs/spec/other.md", product_root=tmp_path)
    held["specified"]["act"] = {"skipped": True}
    assert writeset.compute(change, held=held)["spec"] == []


def test_the_initial_set_is_the_change_and_the_specification(tmp_path: Path):
    ws = writeset.initial()
    assert writeset.covers(ws, "docs/spec/any.md", product_root=tmp_path)
    assert not writeset.covers(ws, "src/app.py", product_root=tmp_path)
    assert not writeset.covers(ws, "tests/test_app.py", product_root=tmp_path)
    assert writeset.standing({}) == ws
    assert writeset.standing({"decomposed": {"act": {"write_set": {"paths": ["x"]}}}}) == {"paths": ["x"]}


def test_a_glob_wider_than_the_primary_root_is_refused_by_name(tmp_path: Path):
    change = _product(tmp_path, roots={"app.a": ["src/a"], "app.b": ["src/b"]}, primary=["app.a"])
    _task(change, "TASK-001", ["src/**"])
    errors = writeset.ownership_errors(change)
    assert len(errors) == 1 and "app.b" in errors[0] and "'src/**'" in errors[0]


def test_paths_inside_the_primary_root_and_unowned_files_pass(tmp_path: Path):
    change = _product(tmp_path, roots={"app.a": ["src/a"], "app.b": ["src/b"]}, primary=["app.a"])
    _task(change, "TASK-001", ["src/a/x.py", "src/a/**", "pom.xml"])
    assert writeset.ownership_errors(change) == []
    assert writeset.compute(change)["unowned"] == ["pom.xml"]


def test_a_related_capability_is_read_only(tmp_path: Path):
    change = _product(tmp_path, roots={"app.a": ["src/a"], "app.b": ["src/b"]}, primary=["app.a"])
    routing = yaml.safe_load((change / "routing.yaml").read_text(encoding="utf-8"))
    routing["claims"]["CR-001"]["related_capabilities"] = ["app.b"]
    (change / "routing.yaml").write_text(yaml.safe_dump(routing), encoding="utf-8")
    _task(change, "TASK-001", ["src/b/y.py"])
    errors = writeset.ownership_errors(change)
    assert errors and "app.b" in errors[0]


def test_tests_are_not_judged_by_ownership(tmp_path: Path):
    change = _product(tmp_path, roots={"app.a": ["src/main/a"], "app.b": ["src/main/b"]}, primary=["app.a"])
    _task(change, "TASK-001", ["src/main/a/A.java"])
    assert writeset.ownership_errors(change) == []  # its test under src/test/** is in `tests`, not `paths`


def test_a_catalog_without_code_roots_refuses_nothing(tmp_path: Path):
    change = _product(tmp_path, roots={"app.a": [], "app.b": []}, primary=["app.a"])
    _task(change, "TASK-001", ["src/**", "pom.xml"])
    assert writeset.ownership_errors(change) == []
    assert writeset.compute(change)["unowned"] == ["pom.xml", "src/**"]
