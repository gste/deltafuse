"""3.4 П6 step 7: the hard switch of a product made by 3.4 before П6.

Its archive is `docs/archive/changes/<date>-<id>` (not moved: readers take the id from change.yaml), it has no
`deltafuse-check.yml`, and a 3.3 archive without a journal is beside it. `init --force` lays the check workflow
down; `check` judges the old archive, counts the 3.3 one as `legacy`, and `next` asks for it once; a new Change
gets its id from the Core.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from deltafuse.core import check as check_core
from tests.fixtures.check_kit import check, cli
from tests.fixtures.lifecycle_driver import Driver, Plan, git, product


def test_a_product_of_3_4_before_p6_is_judged_after_init_force(tmp_path: Path):
    root = product(tmp_path / "p")
    driver = Driver(root, Plan("Fee", answers={"spec": ["accept-spec:Fee"]}))
    final = driver.run()
    assert final["halt"]["kind"] == "done", final
    archive = root / "docs" / "archive" / "changes"
    shutil.move(str(archive / driver.change_id), str(archive / f"2026-11-20-{driver.change_id}"))
    old = archive / "2026-10-01-CHG-101"
    old.mkdir()
    (old / "change.yaml").write_text("id: CHG-101\ntitle: A Change of 3.3\n", encoding="utf-8")
    (root / ".github" / "workflows" / "deltafuse-check.yml").unlink()
    shutil.rmtree(root / ".deltafuse" / "tmp" / "check", ignore_errors=True)
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "a product of 3.4 before П6")

    code, out = cli(root, "init", root, "--force")
    assert code == 0, out
    assert (root / ".github" / "workflows" / "deltafuse-check.yml").is_file()
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "init --force")

    code, data = driver.next()
    assert (data["requirement"] or {}).get("id") == "product.check", data
    code, data = check(root)
    assert code == 0 and data["closed"] == 1 and data["legacy"] == 1 and data["findings"] == [], data
    assert driver.next()[1]["halt"]["kind"] == "done"

    code, out = cli(root, "new", root, "--title", "Next fee", "--json")
    opened = json.loads(out[out.find("{"):])
    assert code == 0 and re.fullmatch(r"CHG-\d{8}-next-fee-[0-9a-f]{4}", opened["change"]), out
    assert check_core.Tree(root).live[0].id == opened["change"]
