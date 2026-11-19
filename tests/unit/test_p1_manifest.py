"""3.4 П1 step 2: the manifest of the code, the specification and a Change."""

from __future__ import annotations

import time
from pathlib import Path

from deltafuse.core import manifest


def _put(root: Path, rel: str, data: str | bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def _product(root: Path, newline: str = "\n") -> Path:
    _put(root, "src/app.py", f"x = 1{newline}y = 2{newline}")
    _put(root, "src/App.java", f"class App {{}}{newline}")
    _put(root, "tests/test_app.py", f"def test(): pass{newline}")
    _put(root, "docs/spec/core.md", f"# Core{newline}{newline}## REQ-01{newline}")
    _put(root, "deploy/run.sh", f"run{newline}")
    _put(root, "src/blob.bin", b"\x00\r\n\x01")
    change = root / "docs" / "changes" / "CHG-001"
    _put(root, "docs/changes/CHG-001/change.yaml", f"id: CHG-001{newline}")
    _put(root, "docs/changes/CHG-001/receipts.jsonl", "{}\n")
    _put(root, "docs/changes/CHG-001/manifests/" + "a" * 64 + ".sha256", "")
    _put(root, "docs/changes/CHG-001/snapshots/" + "b" * 64, "x")
    return change


def test_crlf_and_lf_checkouts_have_one_digest(tmp_path: Path):
    lf = _product(tmp_path / "lf")
    crlf = _product(tmp_path / "crlf", newline="\r\n")
    a = manifest.compute(tmp_path / "lf", lf)
    b = manifest.compute(tmp_path / "crlf", crlf)
    assert {s: manifest.digest(e) for s, e in a.items()} == {s: manifest.digest(e) for s, e in b.items()}
    assert manifest.base_revision(tmp_path / "lf") == manifest.base_revision(tmp_path / "crlf")


def test_sections_hold_what_the_model_says(tmp_path: Path):
    change = _product(tmp_path)
    _put(tmp_path, "pom.xml", "<project/>")
    _put(tmp_path, "target/classes/App.class", b"\xca\xfe")
    _put(tmp_path, "src/__pycache__/app.cpython-314.pyc", b"\x00")
    _put(tmp_path, "README.md", "readme")
    _put(tmp_path, "docs/intake/req.md", "ask")
    sections = manifest.compute(tmp_path, change)
    assert set(sections["code"]) == {"src/app.py", "src/App.java", "src/blob.bin", "tests/test_app.py", "deploy/run.sh"}
    assert set(sections["spec"]) == {"docs/spec/core.md"}
    assert set(sections["change"]) == {"docs/changes/CHG-001/change.yaml"}


def test_the_format_is_sha256sum(tmp_path: Path):
    _product(tmp_path)
    entries = manifest.compute(tmp_path, None, ("spec",))["spec"]
    text = manifest.render(entries)
    assert text == f"{entries['docs/spec/core.md']}  docs/spec/core.md\n"
    assert manifest.digest({}) == manifest.digest(manifest.parse("")[1])


def test_first_full_then_differences_rebuilt_along_the_base_chain(tmp_path: Path):
    change = _product(tmp_path)
    first = manifest.record_tree(tmp_path, change, previous={})
    text = manifest.manifest_path(change, first["code"]).read_text(encoding="utf-8")
    assert not text.startswith("base ")
    _put(tmp_path, "src/app.py", "x = 2\n")
    (tmp_path / "deploy" / "run.sh").unlink()
    _put(tmp_path, "src/new.py", "n = 1\n")
    second = manifest.record_tree(tmp_path, change, previous=first)
    assert second["code"] != first["code"] and second["spec"] == first["spec"]
    delta = manifest.manifest_path(change, second["code"]).read_text(encoding="utf-8").splitlines()
    assert delta[0] == f"base {first['code']}"
    assert sorted(line[:1] for line in delta[1:]) == ["+", "+", "-"]
    rebuilt = manifest.load(change, second["code"])
    assert rebuilt == manifest.compute(tmp_path, change, ("code",))["code"]
    changed = manifest.diff(manifest.load(change, first["code"]), rebuilt)
    assert set(changed) == {"src/app.py", "src/new.py", "deploy/run.sh"}
    assert changed["deploy/run.sh"][1] is None and changed["src/new.py"][0] is None


def test_an_edited_or_orphaned_manifest_does_not_rebuild(tmp_path: Path):
    change = _product(tmp_path)
    first = manifest.record_tree(tmp_path, change, previous={})
    _put(tmp_path, "src/app.py", "x = 3\n")
    second = manifest.record_tree(tmp_path, change, previous=first)
    path = manifest.manifest_path(change, second["code"])
    sha = manifest.compute(tmp_path, change, ("code",))["code"]["src/app.py"]
    path.write_text(path.read_text(encoding="utf-8").replace(sha, "0" * 64), encoding="utf-8")
    assert manifest.load(change, second["code"]) is None
    manifest.manifest_path(change, first["code"]).unlink()
    assert manifest.load(change, second["code"]) is None


def test_the_cost_on_300_files(tmp_path: Path):
    """A benchmark, not an assertion: the manifest is one walk of the tree."""
    for i in range(200):
        _put(tmp_path, f"src/main/java/p/C{i}.java", f"class C{i} {{ int v = {i}; }}\n" * 20)
    for i in range(100):
        _put(tmp_path, f"src/test/java/p/C{i}Test.java", f"class C{i}Test {{}}\n" * 20)
    _put(tmp_path, "pom.xml", "<project/>")
    for i in range(700):
        _put(tmp_path, f"target/classes/p/C{i}.class", b"\xca\xfe\xba\xbe")
    _put(tmp_path, ".deltafuse/config.yaml", "workflow:\n  code_roots: ['src/**', 'pom.xml']\n")
    started = time.perf_counter()
    entries = manifest.compute(tmp_path, None, ("code", "spec"))
    elapsed = time.perf_counter() - started
    assert len(entries["code"]) == 301
    print(f"manifest of {len(entries['code'])} files: {elapsed * 1000:.0f} ms")
