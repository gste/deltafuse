"""3.4 П6 step 2: the Core gives the Change's id - `CHG-<yyyymmdd>-<words>-<4 hex>` (owner's decision 2) - and
the archive is `docs/archive/changes/<id>` (decision 3)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from deltafuse.cli import main
from deltafuse.core import model, receipts
from deltafuse.core.installer import install
from deltafuse.core.scaffold import ScaffoldError, scaffold_change


def test_the_words_come_from_the_title_cyrillic_transliterated():
    assert model.id_words("Комиссия за перевод") == "komissiya-za-perevod"
    assert model.id_words("Щука, ёж и Цапля: съесть!") == "shhuka-yozh-i-czaplya"
    assert model.id_words("Fix the BANNER on start-up") == "fix-the-banner-on"  # four words
    assert model.id_words("an-extraordinarily-long-first-word and more") == "an-extraordinarily-long-first"
    assert model.id_words("supercalifragilisticexpialidocious-and-more-words-here") == \
        "supercalifragilisticexpialidocio"[:32]


@pytest.mark.parametrize("title", ["", "   ", "!!! ???", "日本語"])
def test_a_title_without_words_gives_change(title: str):
    assert model.id_words(title) == "change"


def test_the_id_is_the_date_the_words_and_four_hex_digits():
    cid = model.new_change_id("Комиссия за перевод", today="20261123")
    assert re.fullmatch(r"CHG-20261123-komissiya-za-perevod-[0-9a-f]{4}", cid), cid
    assert model.CHANGE_ID.match(cid)


def test_an_id_taken_in_the_tree_is_drawn_again(monkeypatch):
    import secrets

    draws = iter(["3f9a", "3f9a", "0b1e"])
    monkeypatch.setattr(secrets, "token_hex", lambda n: next(draws))
    taken = {"CHG-20261123-rate-3f9a"}
    assert model.new_change_id("rate", taken, today="20261123") == "CHG-20261123-rate-0b1e"


def test_new_takes_the_title_and_gives_the_id(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    assert main(["new", str(tmp_path), "--title", "Комиссия за перевод", "--intent", "bugfix", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    cid = payload["change"]
    assert re.fullmatch(r"CHG-\d{8}-komissiya-za-perevod-[0-9a-f]{4}", cid), cid
    assert Path(payload["path"]) == (tmp_path / "docs" / "changes" / cid).resolve()
    import yaml

    data = yaml.safe_load((tmp_path / "docs" / "changes" / cid / "change.yaml").read_text(encoding="utf-8"))
    assert (data["id"], data["title"], data["intent"]) == (cid, "Комиссия за перевод", "bugfix")


def test_new_refuses_a_positional_id_and_a_missing_title(tmp_path: Path, repo_root: Path, capsys):
    install(target_dir=tmp_path, framework_root=repo_root)
    for argv in (["new", str(tmp_path), "CHG-001", "--title", "x"], ["new", str(tmp_path)]):
        with pytest.raises(SystemExit) as raised:
            main(argv)
        assert raised.value.code == 2
        assert '--title "<title>"' in capsys.readouterr().err
    assert not list((tmp_path / "docs" / "changes").glob("CHG-*"))


def test_an_id_an_archived_change_carries_is_taken_by_its_change_yaml(tmp_path: Path, repo_root: Path):
    """The archive is found by change.yaml's id, not by the directory's name (an archive of an earlier Core is
    `<date>-<id>`)."""
    install(target_dir=tmp_path, framework_root=repo_root)
    old = tmp_path / "docs" / "archive" / "changes" / "2026-11-20-CHG-001"
    old.mkdir(parents=True)
    (old / "change.yaml").write_text("schema_version: 3\nid: CHG-001\ntitle: Old\nroute: code\nintent: feature\n",
                                     encoding="utf-8")
    with pytest.raises(ScaffoldError, match="taken"):
        scaffold_change(tmp_path, "CHG-001")


def test_two_directories_of_one_id_are_both_indexed(tmp_path: Path):
    """`change_dirs` gave an index by id: a second directory with the same id was lost for the Core."""
    for home, name in (("docs/changes", "CHG-001"), ("docs/archive/changes", "CHG-001"),
                       ("docs/archive/changes", "2026-11-20-CHG-001")):
        folder = tmp_path / home / name
        folder.mkdir(parents=True)
        (folder / "change.yaml").write_text("id: CHG-001\n", encoding="utf-8")
    found = receipts.change_dirs(tmp_path)
    assert [cid for cid, _ in found] == ["CHG-001"] * 3
    assert found[0][1] == tmp_path / "docs" / "changes" / "CHG-001"  # a live one first
    assert receipts.find_change_dir(tmp_path, "CHG-001") == tmp_path / "docs" / "changes" / "CHG-001"


def test_the_archive_is_named_by_the_id(tmp_path: Path, repo_root: Path):
    from deltafuse.core.decide import apply_decision

    install(target_dir=tmp_path, framework_root=repo_root)
    change = scaffold_change(tmp_path, title="Close me")
    apply_decision(change, close=True, status="rejected", note="not wanted")
    dest = tmp_path / "docs" / "archive" / "changes" / change.name
    assert dest.is_dir() and not change.exists()
    assert [r["act"]["dest"] for r in receipts.records(dest) if r["kind"] == "archive"] == [
        f"docs/archive/changes/{change.name}"]
