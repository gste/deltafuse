"""E2E of 3.4 П6 step 6: red after a merge reaches the Worker through `next`.

The merge leaves the tree without a record of a check; `next` asks the Worker to run `deltafuse check`
(`product.check`). The check is red - B's code breaks A's frozen test - and writes the intake
`docs/intake/check-<date>-<head>.md`. `next` proposes a bugfix Change for it (`intent` from the intake), the
driver walks it to the archive, and the tree is green: `check` exits 0, `next` says `done`. A Change closed
without a merge writes the record itself: no second run is asked for.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from deltafuse.core import check as check_core
from tests.fixtures.check_kit import ProbeDriver, a_frozen_test, base, check, cli, merge, run_branch
from tests.fixtures.lifecycle_driver import Plan, Task, git


class BugfixDriver(ProbeDriver):
    """The Worker that opens the Change `next` proposes for a check intake: the intake in the request's `sources`."""

    def __init__(self, root: Path, plan: Plan, source: str, **kw: Any) -> None:
        super().__init__(root, plan, **kw)
        self.source = source

    def act(self, data: dict[str, Any]) -> list[str]:
        if (data.get("requirement") or {}).get("id") == "intake.request":
            self.write_form(data, [self.plan.claim_kind], ["Alpha needs the rate of 1 again."]
                            + ["The merge broke a frozen test.\n\n## Provenance\n\n" + self.source],
                            free=[self.source], items=len(self.plan.tasks))
            return []
        return super().act(data)


def test_red_after_a_merge_goes_to_a_bugfix_and_back_to_green(tmp_path: Path):
    root = tmp_path / "p"
    base(root)
    plan_a = Plan("Alpha", tasks=[Task("TASK-001", "ALPHA = True", capability="system.alpha",
                                       ref="docs/spec/alpha.md#REQ-02", file="src/alpha.py")],
                  before={"declared.red": a_frozen_test}, answers={"spec": ["accept-spec:Alpha"]})
    a = ProbeDriver(root, plan_a)
    run_branch(root, "a", a)
    assert a.next()[1]["halt"]["kind"] == "done"  # the close wrote the record: no second run asked for
    plan_b = Plan("Fee", tasks=[Task("TASK-001", "FEE = 2", capability="system.core",
                                     ref="docs/spec/core.md#REQ-02", file="src/config.py")],
                  answers={"spec": ["accept-spec:Fee"]})
    run_branch(root, "b", ProbeDriver(root, plan_b, rewrite=("RATE = 1", "RATE = 2\nFEE = 2"), tag="b"))
    merge(root, "a", "b")

    code, data = a.next()
    assert code == 0 and (data["requirement"] or {}).get("id") == "product.check", data
    assert data["do"] == ["deltafuse check <product-root>"], data
    code, red = check(root)
    assert code == 1 and [f["rule"] for f in red["findings"]] == ["frozen-failed"], red
    intake = red["intake"]
    assert intake.startswith("docs/intake/check-") and (root / intake).is_file(), red
    assert check_core.intake_intent(root, intake) == "bugfix"
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "the check's intake")

    code, data = a.next()
    assert code == 0 and data["intake_pending"] and data["step"] == "intake", data
    assert data["do"] == ['deltafuse new <product-root> --title "<title>" --intent bugfix'], data
    plan_c = Plan("Rate back", intent="bugfix", spec_change=False, claim_kind="constraint",
                  tasks=[Task("TASK-001", "RATE = 1", capability="system.core", ref="docs/spec/core.md#REQ-01",
                              file="src/config.py", delta="none")])
    c = BugfixDriver(root, plan_c, intake, rewrite=("RATE = 2", "RATE = 1"), tag="c")
    final = c.run()
    assert final["halt"]["kind"] == "done", final
    assert not (root / intake).exists() and (root / "docs" / "archive" / "intake" / Path(intake).name).is_file()

    code, green = check(root, "--ci")
    assert code == 0 and green["findings"] == [], green
    code, data = c.next()
    assert data["halt"]["kind"] == "done", data
    kinds = {argv[0] for argv in c.commands}
    assert "check" not in kinds  # the bugfix's close wrote the record


def test_a_green_check_removes_the_intake_no_change_took(tmp_path: Path):
    root = tmp_path / "p"
    base(root)
    plan_a = Plan("Alpha", tasks=[Task("TASK-001", "ALPHA = True", capability="system.alpha",
                                       ref="docs/spec/alpha.md#REQ-02", file="src/alpha.py")],
                  before={"declared.red": a_frozen_test}, answers={"spec": ["accept-spec:Alpha"]})
    run_branch(root, "a", ProbeDriver(root, plan_a))
    config = root / "src" / "config.py"
    config.write_text("RATE = 2\n", encoding="utf-8")  # a hand edit breaks A's test
    code, red = check(root)
    assert code == 1 and (root / red["intake"]).is_file(), red
    config.write_text("RATE = 1\n", encoding="utf-8")
    code, green = check(root)
    assert code == 0 and not (root / red["intake"]).exists(), green
    assert check_core.record_of(root)["exit"] == 0
    code, out = cli(root, "next", root)
    assert "halt: done" in out, out
