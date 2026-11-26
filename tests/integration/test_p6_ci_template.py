"""3.4 П6 step 7 (owner's decision 10): `deltafuse check` in CI is its own workflow, `deltafuse-check.yml`; the leash
workflow loses its `Product tests` step (`python -m pytest -q` when `tests/` existed - nothing on a Maven product)
and its dead copies of the install branches. `init --force` lays down the missing file and leaves the product's
leash workflow as the product edited it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.fixtures.leash_walk import REPO_ROOT, env, git, product_at, walk  # noqa: F401 - fixtures

WORKFLOWS = REPO_ROOT / "process" / "templates" / ".github" / "workflows"
CHECK = WORKFLOWS / "deltafuse-check.yml"
LEASH = WORKFLOWS / "deltafuse-leash.yml"


def _step(path: Path, job: str, name: str) -> str:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    return next(step["run"] for step in workflow["jobs"][job]["steps"] if step.get("name") == name)


def test_the_check_workflow_runs_check_on_pull_requests_and_pushes():
    workflow = yaml.safe_load(CHECK.read_text(encoding="utf-8"))
    triggers = workflow.get("on") or workflow.get(True)  # YAML 1.1 reads `on` as true
    assert "pull_request" in triggers and "push" in triggers, triggers
    script = _step(CHECK, "check", "Check")
    assert 'python -m deltafuse check . --ci --base "$BASE"' in script and "python -m deltafuse check . --ci" in script
    checkout = next(s for s in workflow["jobs"]["check"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["fetch-depth"] == 0


def test_the_leash_workflow_runs_no_product_tests_and_installs_once():
    text = LEASH.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    names = [s.get("name") for s in workflow["jobs"]["leash"]["steps"]]
    assert "Product tests" not in names and "pytest" not in text, names
    install = _step(LEASH, "leash", "Install pinned DeltaFuse")
    assert install.count("[ -d vendor/deltafuse ]") == 1 and install.count("[ -d deltafuse ]") == 1, install


@pytest.mark.parametrize("name", ["deltafuse-check.yml", "deltafuse-leash.yml"])
def test_the_bundled_copies_are_the_templates(repo_root: Path, name: str):
    bundled = repo_root / "src" / "deltafuse" / "assets" / "templates" / ".github" / "workflows" / name
    assert bundled.read_bytes().replace(b"\r\n", b"\n") == (WORKFLOWS / name).read_bytes().replace(b"\r\n", b"\n")


def test_the_check_step_judges_a_clean_checkout(product_at, tmp_path: Path):
    root, _ = product_at("converged")
    clone = tmp_path / "checkout"
    subprocess.run(["git", "clone", "-q", str(root), str(clone)], check=True, capture_output=True, env=env())
    head = git(clone, "rev-parse", "HEAD").stdout.strip()
    base = git(clone, "rev-list", "--max-parents=0", "HEAD").stdout.split()[0]
    script = _step(CHECK, "check", "Check").replace("${{ github.event_name }}", "push") \
        .replace("${{ github.event.before }}", base).replace("${{ github.event.pull_request.base.sha }}", base)
    assert "${{" not in script and head
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash")
    environment = env()
    environment["PATH"] = str(Path(sys.executable).parent) + os.pathsep + environment["PATH"]
    environment["CI"] = "true"
    proc = subprocess.run([bash, "-e", "-c", script], cwd=clone, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=environment)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "check: green over 1 closed Changes" in proc.stdout, proc.stdout
    assert not (clone / ".deltafuse" / "tmp" / "check").exists()  # `--ci` writes nothing


def test_init_force_lays_down_the_check_workflow_and_leaves_the_leash_one(tmp_path: Path):
    from deltafuse.cli import main
    from deltafuse.core.installer import install

    root = tmp_path / "p"
    root.mkdir()
    install(target_dir=root, framework_root=REPO_ROOT)
    workflows = root / ".github" / "workflows"
    assert (workflows / "deltafuse-check.yml").is_file()
    (workflows / "deltafuse-check.yml").unlink()  # a product installed before 3.4 П6
    leash = workflows / "deltafuse-leash.yml"
    leash.write_text(leash.read_text(encoding="utf-8") + "# the product's own edit\n", encoding="utf-8")
    edited = leash.read_bytes()
    assert main(["init", str(root), "--force"]) == 0
    assert (workflows / "deltafuse-check.yml").read_bytes().replace(b"\r\n", b"\n") == \
        CHECK.read_bytes().replace(b"\r\n", b"\n")
    assert leash.read_bytes() == edited
