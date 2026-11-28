"""3.4 П2, step 3: `deltafuse decide <root> --allow <path>... --note` - the human's allowance.

Until 3.4 a human's own commit outside every Change (a README line, a `.gitignore` entry, a change
of the human's settings) went through `git commit --no-verify`, and CI refused it in the range of a
pull request. The allowance is a product-level `allow` record: the files with these bytes.
"""

from __future__ import annotations

import json

import yaml

from deltafuse.core import receipts
from tests.fixtures.leash_walk import cli, commit, git, leash, product_at, put, set_workflow, walk  # noqa: F401


def _allow(root, *paths, note="the human's own edit"):
    return cli("decide", root, "--allow", *paths, "--note", note, "--json", check=False)


def test_a_readme_edit_passes_the_hook_and_ci_with_the_allowance(product_at):
    root, _ = product_at("converged")
    start = git(root, "rev-parse", "HEAD").stdout.strip()
    put(root, "README.md", "# Product\n\nA line of the human's.\n")
    refused = commit(root, "readme", verify=True)
    assert refused.returncode != 0 and "README.md" in refused.stdout + refused.stderr
    code, out = _allow(root, "README.md")
    assert code == 0, out
    result = json.loads(out[out.index("{"):])
    assert result["gate"] == "allow" and list(result["allowed"]) == ["README.md"]
    record = result["written"][0]
    assert record.startswith(".deltafuse/receipts/") and "git add -f" in result["commit"]
    data = json.loads((root / record).read_text(encoding="utf-8"))
    assert data["kind"] == "allow" and data["by"] == "human" and data["act"] == {"subject": "allow", "decision": "accepted",
                                                                       "note": "the human's own edit"}
    assert data["who"]  # 3.4 П5: who allowed it
    assert data["paths"] == {"README.md": receipts.file_digest(root / "README.md")}
    assert commit(root, "readme", verify=True).returncode == 0
    code, payload = leash(root, "--base", start, "--head", "HEAD")
    assert code == 0 and payload["violations"] == [], payload


def test_other_bytes_need_a_new_allowance(product_at):
    root, _ = product_at("converged")
    put(root, ".gitignore", (root / ".gitignore").read_text(encoding="utf-8") + "build/\n")
    assert _allow(root, ".gitignore")[0] == 0
    put(root, ".gitignore", (root / ".gitignore").read_text(encoding="utf-8") + "dist/\n")
    refused = commit(root, "gitignore", verify=True)
    assert refused.returncode != 0 and ".gitignore" in refused.stdout + refused.stderr


def test_a_deletion_and_a_directory(product_at):
    root, _ = product_at("converged")
    put(root, "notes/a.txt", "a\n")
    put(root, "notes/b.txt", "b\n")
    (root / "src" / "existing.py").unlink()
    code, out = _allow(root, "notes", "src/existing.py")
    assert code == 0, out
    allowed = json.loads(out[out.index("{"):])["allowed"]
    assert allowed["notes/a.txt"] != "deleted" and "notes/b.txt" in allowed
    assert allowed["src/existing.py"] == "deleted"
    assert commit(root, "notes", verify=True).returncode == 0


def test_globs_the_pin_and_the_cores_records_are_refused(product_at):
    root, _ = product_at("converged")
    for args, word in ((("src/*.py",), "glob"), ((".deltafuse/lock.yaml",), "pin"),
                       ((".deltafuse/gate-password.yaml",), "Core-owned")):
        code, out = _allow(root, *args)
        assert code == 1 and word in out, out
    code, out = cli("decide", root, "--allow", "README.md", check=False)
    assert code == 1 and "--note" in out
    code, out = cli("decide", root, "--allow", "README.md", "--status", "accepted", "--note", "x", check=False)
    assert code == 1 and "goes alone" in out


def test_a_change_of_code_roots_with_the_allowance_passes_ci(product_at):
    root, _ = product_at("converged")
    start = git(root, "rev-parse", "HEAD").stdout.strip()
    set_workflow(root, code_roots=["src/**", "tests/**", "lib/**"])
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "roots", "--no-verify")
    code, payload = leash(root, "--base", start, "--head", "HEAD")
    assert code == 1 and any("code_roots" in v for v in payload["violations"]), payload
    assert _allow(root, ".deltafuse/config.yaml", note="lib/ is product code")[0] == 0
    git(root, "add", "-A")
    git(root, "add", "-f", ".deltafuse/receipts")
    git(root, "commit", "-q", "-m", "allowance", "--no-verify")
    code, payload = leash(root, "--base", start, "--head", "HEAD")
    assert code == 0 and payload["violations"] == [], payload
    data = yaml.safe_load((root / ".deltafuse" / "config.yaml").read_text(encoding="utf-8"))
    assert "lib/**" in data["workflow"]["code_roots"]
