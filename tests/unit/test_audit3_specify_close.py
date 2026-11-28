"""The Specify close pass proposes and then runs `next`; it never runs `advance --gate specified`.

Audit 3 (A-11, B-7): the skill, using.md and the `next` reason told the Worker to close Specify
with `deltafuse advance <change-dir> --gate specified`. That call always fails there - before the
verdict the gate needs the human's acceptance, after it the Change is already `specified`
(decide applied the gate) - and its error named `deltafuse decide`, a command the Worker could
run itself with no password set.
"""

from __future__ import annotations

import json
from pathlib import Path

from deltafuse.cli import main
from deltafuse.core.installer import install
from tests.fixtures.change_builder import MockChangeBuilder
from tests.unit.test_decide import _change_status, _spec_proposed

REPO = Path(__file__).resolve().parents[2]


def _all_slices_specified(tmp_path: Path, repo_root: Path) -> MockChangeBuilder:
    install(target_dir=tmp_path, framework_root=repo_root)
    builder = MockChangeBuilder(tmp_path, change_id="CHG-301", title="Close").step_intake().step_analyze()
    builder._core_advance("analyzed")
    spec = tmp_path / "docs" / "spec" / "core.md"  # the slice changes a requirement (3.4 П4: else no prose is due)
    spec.write_text(spec.read_text(encoding="utf-8") + "\n## REQ-02\n\nNew.\n", encoding="utf-8")
    builder.done_bit("specify", "system.core")  # the slice's Specify done
    return builder


def test_next_close_pass_proposes_and_names_next_not_advance(tmp_path: Path, repo_root: Path, capsys):
    """3.4 П9: the Worker's last Specify write is the spec delta and `done`; the verdict is a halt
    for the human. The Worker is told neither `advance --gate specified` nor `decide`."""
    builder = _all_slices_specified(tmp_path, repo_root)
    assert main(["next", str(builder.change_dir), "--human"]) == 0
    out, _ = capsys.readouterr()
    assert "requirement: specified.delta (worker)" in out
    assert "--gate specified" not in out and "advance" not in out
    assert "deltafuse decide" not in out
    assert f"do: deltafuse done {builder.change_dir.relative_to(tmp_path).as_posix()}" in out

    (builder.change_dir / "spec-delta.md").write_text(
        "---\nchange: CHG-301\n"
        "---\n\n## system.core\n\nDelta.\n",
        encoding="utf-8",
    )
    builder.vouch_written()  # as the Writer records it (3.4 П10)
    assert main(["next", str(builder.change_dir), "--json"]) == 1
    data = json.loads(capsys.readouterr()[0])
    assert data["requirement"] == {"id": "specified.verdict", "owner": "human", "unit": None}
    assert data["do"] == []  # the Worker stops; only the human's halt names `decide`
    assert "advance" not in data["instruction"]
    assert data["halt"]["kind"] == "spec"


def test_done_before_the_verdict_names_no_decide_command(tmp_path: Path, repo_root: Path, capsys):
    """3.4 П9: `done` records nothing past the Worker's part; its answer gives the Worker no command
    (`do` is empty) and no `decide` in its instruction - only the human's halt names them."""
    builder = _spec_proposed(tmp_path, repo_root, "CHG-302", "proposed")
    assert main(["done", str(builder.change_dir), "--json"]) == 1
    data = json.loads(capsys.readouterr()[0])
    assert data["requirement"]["id"] == "specified.verdict" and data["recorded"] == []
    assert "waits for the human's verdict" in data["instruction"]
    assert data["do"] == [] and "deltafuse decide" not in data["instruction"]
    from deltafuse.core.gates import fold

    assert fold(builder.change_dir).held.get("specified") is None  # the gate waits for the human


def test_done_after_the_verdict_answers_as_next(tmp_path: Path, repo_root: Path, capsys):
    """The twin path: the human accepted (decide recorded the gate) and the Worker then says `done`:
    nothing to record, and the answer names the next step - Decompose."""
    builder = _spec_proposed(tmp_path, repo_root, "CHG-303", "proposed")
    assert main(["decide", str(builder.change_dir), "--spec", "--status", "accepted"]) == 0
    capsys.readouterr()
    assert main(["done", str(builder.change_dir), "--json"]) == 0
    data = json.loads(capsys.readouterr()[0])
    assert data["recorded"] == [] and data["requirement"]["id"] == "decomposed.tasks"
    assert "deltafuse decide" not in json.dumps(data)


def test_skill_and_using_close_with_next():
    for rel in (
        "process/skills/specify/SKILL.md",
        "src/deltafuse/assets/skills/specify/SKILL.md",
        "docs/using.md",
        "docs/using.ru.md",
        "docs/workflow.md",
        "docs/workflow.ru.md",
    ):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "--gate specified`" not in text.replace("advance --gate specified` yet", ""), rel
