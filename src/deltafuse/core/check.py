"""What a closed Change pins, and who saw whom (3.4 П6, `deltafuse check`).

DeltaFuse vouches for a Change on the tree of its branch; a merge is an event of its own. After it the
Core judges, from the records the closed Changes carry in their archive and nothing new, whether the
tree still holds what they pinned:

- a section of the specification with the text the human accepted (`act.delta` of the standing accepted
  verdict on `spec`);
- a frozen test with its oracle (`red_oracle_tests` of the Red of every live task of a Change whose
  `converged` gate is recorded), which passes;
- the requirement such a task delivers (`spec_refs`);
- the Change's id.

A pin stands until an **act** of the human that saw it replaces it. Acts:

- an accepted verdict on `spec` of any Change, over the sections of its `act.delta`;
- the human's allowance (`decide --allow`), over the sections of the specification files it names
  (`act.anchors`; a section it saw and the file no longer holds - `removed`) and the files it names;
- a converged Change that changed a file under its gates (another digest in its `converged` manifest
  than in its `intake` one), over that file.

A verdict and an allowance record `over` when they are written: per section (and per file), the acts on
it that stood in the tree then - the heads, by the same function `check` reads them with. A converged
Change saw a frozen test it found in place: its baseline run froze it with the same oracle (`frozen`,
the one definition of the tests a Change found). So "the latest verdict of the human" is who saw whom,
not the clock: two acts that did not see each other are both heads, and the tree is red.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from deltafuse.core import receipts

OVER = "over"


# --- the Changes in the tree -------------------------------------------------------------------------


@dataclass
class ChangeRow:
    """A Change in the tree: its id, its directory, whether it is archived, its journal's fold."""

    id: str
    path: Path
    archived: bool
    _fold: Any = None

    @property
    def fold(self) -> Any:
        if self._fold is None:
            from deltafuse.core.gates import fold

            self._fold = fold(self.path)
        return self._fold

    @property
    def converged(self) -> bool:
        return "converged" in self.fold.held


class Tree:
    """The product as `check` reads it, once per call: every Change with a 3.4 journal (the archive before
    3.4 is counted, not judged), their folds, the acts and the pins."""

    def __init__(self, product_root: Path | str) -> None:
        self.root = Path(product_root)
        self.changes: list[ChangeRow] = []
        self.legacy = 0
        for cid, folder in receipts.change_dirs(self.root):
            archived = receipts.CHANGE_HOMES[1] in folder.as_posix()
            if not receipts.journal_path(folder).is_file():
                self.legacy += archived
                continue
            self.changes.append(ChangeRow(cid, folder, archived))
        self._cache: dict[str, Any] = {}

    def cached(self, key: str, make: Any) -> Any:
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    @property
    def closed(self) -> list[ChangeRow]:
        return [c for c in self.changes if c.archived]

    @property
    def live(self) -> list[ChangeRow]:
        return [c for c in self.changes if not c.archived]


# --- acts ---------------------------------------------------------------------------------------------


@dataclass
class Act:
    """An act of the human over sections of the specification and files: its id (the digest of its record),
    who made it (a Change id, or `allow`), what it holds on each key, and the acts it saw there."""

    id: str
    by: str
    on: dict[str, str]
    over: dict[str, list[str]] = field(default_factory=dict)
    record: dict[str, Any] = field(default_factory=dict, repr=False)

    def saw(self, key: str) -> list[str]:
        return list(self.over.get(key) or [])


def _over(act: dict[str, Any]) -> dict[str, list[str]]:
    raw = act.get(OVER)
    if not isinstance(raw, dict):
        return {}
    return {str(k): [str(i) for i in v] for k, v in raw.items() if isinstance(v, list)}


def verdict_act(change: ChangeRow) -> Act | None:
    """The Change's standing accepted verdict on its specification as an act; None without one."""
    row = change.fold.spec_verdict()
    act = (row or {}).get("act") or {}
    if act.get("decision") != "accepted" or not receipts.intact(row):
        return None
    delta = act.get("delta") if isinstance(act.get("delta"), dict) else {}
    return Act(str(row.get("digest")), change.id, {str(k): str(v) for k, v in delta.items()}, _over(act), row)


def allowance_act(row: dict[str, Any]) -> Act:
    """A product-level `allow` record as an act: the sections of the specification files it names as they
    were (`removed` for a section it saw that the file no longer held), and the files by their digests."""
    from deltafuse.core.spec_acceptance import ANCHORS, REMOVED, is_anchor_file

    act = row.get("act") or {}
    over = _over(act)
    on = {str(k): str(v) for k, v in (act.get(ANCHORS) or {}).items()} if isinstance(act.get(ANCHORS), dict) else {}
    for key in over:
        if is_anchor_file(key.split("#", 1)[0]):
            on.setdefault(key, REMOVED)
    for rel, digest in (row.get("paths") or {}).items():
        on.setdefault(str(rel), str(digest))
    return Act(str(row.get("digest")), "allow", on, over, row)


def allowances(product_root: Path | str) -> list[dict[str, Any]]:
    """The human's allowances, each after every allowance it saw (`over`), else by time: the order they are
    applied in (3.4 П6 decision 1 - it replaces the wait for the next second)."""
    rows = [r for r in receipts.product_records(product_root) if r.get("kind") == "allow"]
    return _seen_first(rows)


def _seen_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {str(r.get("digest")) for r in rows}
    out: list[dict[str, Any]] = []
    done: set[str] = set()
    pending = list(rows)
    while pending:
        for index, row in enumerate(pending):
            before = {i for seen in _over(row.get("act") or {}).values() for i in seen if i in ids}
            if before <= done:
                out.append(row)
                done.add(str(row.get("digest")))
                del pending[index]
                break
        else:  # a cycle cannot be written (an act sees only what stood before it); read the rest by time
            out += pending
            break
    return out


def section_acts(tree: Tree, *, exclude: Path | None = None) -> list[Act]:
    """Every act on sections of the specification in the tree: the standing accepted verdicts of every Change,
    live and closed (but *exclude*), and the allowances that name a specification file."""
    from deltafuse.core.spec_acceptance import ANCHORS

    def make() -> list[Act]:
        out: list[Act] = []
        for change in tree.changes:
            act = verdict_act(change)
            if act is not None:
                out.append(act)
        for row in allowances(tree.root):
            if isinstance((row.get("act") or {}).get(ANCHORS), dict):
                out.append(allowance_act(row))
        return out

    acts = tree.cached("section_acts", make)
    if exclude is None:
        return acts
    here = Path(exclude).resolve()
    skip = {c.id for c in tree.changes if c.path.resolve() == here}
    return [a for a in acts if a.by not in skip or a.by == "allow"]


def heads(acts: Iterable[Act], key: str) -> list[Act]:
    """The acts on *key* no act on it saw."""
    on = [a for a in acts if key in a.on]
    seen = {i for a in on for i in a.saw(key)}
    return [a for a in on if a.id not in seen]


def section_keys(acts: Iterable[Act]) -> set[str]:
    from deltafuse.core.spec_acceptance import is_anchor_file

    return {k for a in acts for k in a.on if is_anchor_file(k.split("#", 1)[0])}


# --- frozen tests -------------------------------------------------------------------------------------


@dataclass
class Freeze:
    """The oracle one task of a converged Change froze (its Red's `red_oracle_tests`)."""

    change: ChangeRow
    task: str
    record: dict[str, Any]
    red: dict[str, Any]
    meta: dict[str, Any]

    @property
    def id(self) -> str:
        return f"{self.change.id}/{self.task}"

    def entries(self, rel: str | None = None) -> list[dict[str, Any]]:
        rows = [*(self.record.get("tests") or []), *(self.record.get("files") or [])]
        return [e for e in rows if isinstance(e, dict) and (rel is None or str(e.get("path")) == rel)]

    @property
    def files(self) -> list[str]:
        return sorted({str(e.get("path")) for e in self.entries()})


def _mapping(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def change_freezes(change: ChangeRow) -> list[Freeze]:
    """The freezes of a Change: Red's oracle of each task not cancelled."""
    from deltafuse.core.frontmatter import iter_frontmatter
    from deltafuse.core.gates import closed_tasks

    closed = closed_tasks(change.path)
    out: list[Freeze] = []
    for _, meta in iter_frontmatter(change.path / "tasks"):
        tid = meta.get("id")
        if not isinstance(tid, str) or closed.get(tid) == "cancelled":
            continue
        red = _mapping(change.path / "evidence" / "red" / f"{tid}.yaml")
        record = red.get("red_oracle_tests")
        if isinstance(record, dict):
            out.append(Freeze(change, tid, record, red, meta))
    return sorted(out, key=lambda f: f.task)


def freezes(tree: Tree) -> list[Freeze]:
    """Every freeze a closed Change pins: those of the Changes whose `converged` gate is recorded (a Change the
    human closed before it had no test to pass)."""
    return tree.cached("freezes", lambda: [f for c in tree.closed if c.converged for f in change_freezes(c)])


def freezes_on(tree: Tree, rel: str) -> list[Freeze]:
    return [f for f in freezes(tree) if rel in f.files]


def change_file_act(tree: Tree, change: ChangeRow) -> Act | None:
    """A converged Change's act over the files it changed under its gates (its `intake` manifest against its
    `converged` one): it saw a freeze on such a file when its baseline run froze every entry of it on that file
    with the same oracle - the test was there, as frozen, when the Change began (3.4 П5, `frozen`)."""
    from deltafuse.core import manifest
    from deltafuse.core.test_runs import baseline_record

    intake, conv = change.fold.held.get("intake"), change.fold.held.get("converged")
    if intake is None or conv is None:
        return None
    before = manifest.load(change.path, (intake.get("tree") or {}).get("code")) or {}
    after = manifest.load(change.path, (conv.get("tree") or {}).get("code")) or {}
    changed = sorted(rel for rel in set(before) | set(after) if before.get(rel) != after.get(rel))
    if not changed:
        return None
    frozen = (baseline_record(change.path) or {}).get("frozen") or {}
    found = [*(frozen.get("tests") or []), *(frozen.get("files") or [])] if isinstance(frozen, dict) else []
    over: dict[str, list[str]] = {}
    for rel in changed:
        seen = [f.id for f in freezes_on(tree, rel) if f.change is not change
                and all(entry in found for entry in f.entries(rel))]
        if seen:
            over[rel] = seen
    on = {rel: str(after.get(rel, receipts.DELETED)) for rel in changed}
    return Act(f"{change.id}:converged", change.id, on, over, conv)


def file_acts(tree: Tree) -> list[Act]:
    """Every act over files: the human's allowances and the files converged Changes changed."""

    def make() -> list[Act]:
        out = [allowance_act(row) for row in allowances(tree.root)]
        for change in tree.closed:
            if change.converged:
                act = change_file_act(tree, change)
                if act is not None:
                    out.append(act)
        return out

    return tree.cached("file_acts", make)


def replaced(tree: Tree, freeze: Freeze, rel: str) -> bool:
    """An act that saw the freeze changed its file: the pin is replaced (decision 6)."""
    return any(freeze.id in act.saw(rel) for act in file_acts(tree) if rel in act.on)


# --- `over`: what an act saw, written with it -----------------------------------------------------------


def over_sections(product_root: Path | str, keys: Iterable[str], *, exclude: Path | None = None) -> dict[str, list[str]]:
    """The `over` of an accepted verdict on these sections: per section, the heads of the acts on it in the tree
    now (the Change's own left out)."""
    tree = Tree(product_root)
    acts = section_acts(tree, exclude=exclude)
    out: dict[str, list[str]] = {}
    for key in sorted(set(keys)):
        seen = sorted(a.id for a in heads(acts, key))
        if seen:
            out[key] = seen
    return out


def over_allowance(product_root: Path | str, files: Iterable[str]) -> dict[str, list[str]]:
    """The `over` of an allowance of these files: per section of each specification file, the heads of the acts
    on it now; per file, the freezes on it that stand now."""
    from deltafuse.core.spec_acceptance import is_anchor_file, sections_now

    tree = Tree(product_root)
    files = sorted(set(files))
    acts = section_acts(tree)
    out: dict[str, list[str]] = {}
    spec = [rel for rel in files if is_anchor_file(rel)]
    keys = set(sections_now(product_root, spec)) | {k for k in section_keys(acts)
                                                     if any(k == rel or k.startswith(rel + "#") for rel in spec)}
    for key in sorted(keys):
        seen = sorted(a.id for a in heads(acts, key))
        if seen:
            out[key] = seen
    for rel in files:
        seen = sorted(f.id for f in freezes_on(tree, rel) if not replaced(tree, f, rel))
        if seen:
            out[rel] = seen
    return out
