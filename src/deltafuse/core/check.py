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


# --- the rules (section 2.3) ----------------------------------------------------------------------------

EXIT_GREEN, EXIT_RED, EXIT_CANNOT = 0, 1, 2


class CannotJudge(Exception):
    """`check` cannot judge the tree (exit 2): not a product, the pin, no test templates, a blocked run."""


def in_progress(tree: Tree) -> set[str]:
    """The sections a live Change is changing under its own gates: in its difference, and not as its standing
    accepted verdict holds them (they are its Specify's to judge, not a pin yet)."""
    from deltafuse.core.spec_acceptance import difference

    out: set[str] = set()
    for change in tree.live:
        diff = difference(change.path, tree.root) or {}
        act = verdict_act(change)
        held = act.on if act is not None else {}
        out.update(k for k, v in diff.items() if held.get(k) != v)
    return out


def section_findings(tree: Tree) -> list[dict[str, Any]]:
    """R1: every section an act is on has one head, and the disk holds its text. Heads that did not see each other
    but accepted the same text hold too: nothing either accepted was lost."""
    from deltafuse.core.spec_acceptance import REMOVED, sections_now

    acts = section_acts(tree)
    now = sections_now(tree.root)
    busy = in_progress(tree)
    out: list[dict[str, Any]] = []
    for key in sorted(section_keys(acts) - busy):
        found = heads(acts, key)
        disk = now.get(key, REMOVED)
        # One head, or heads that accepted the same text (two branches made the same edit), and the disk holds it.
        if found and {a.on[key] for a in found} == {disk}:
            continue
        out.append({"rule": "section", "section": key, "disk": disk,
                    "heads": [{"by": a.by, "digest": a.on[key], "act": a.id} for a in sorted(found, key=lambda a: a.by)]})
    return out


def standing_files(tree: Tree, freeze: Freeze) -> list[str]:
    """The files of a freeze no act that saw it replaced."""
    return [rel for rel in freeze.files if not replaced(tree, freeze, rel)]


def freeze_findings(tree: Tree) -> list[dict[str, Any]]:
    """R2: a frozen test of a converged Change has the oracle Red froze, unless an act that saw the freeze changed
    its file. R5: the requirement its task delivers is in the specification while the test stands."""
    from deltafuse.core.oracle import red_oracle_changes
    from deltafuse.core.spec_acceptance import MISSING, section_digest

    out: list[dict[str, Any]] = []
    for freeze in freezes(tree):
        kept = set(standing_files(tree, freeze))
        if not kept:
            continue
        # The configuration on the tests' path (`config`) is the suite's to judge (R3): a later Change that changes
        # pyproject.toml under its gates moves it for every freeze before it, and it has no file to be replaced by.
        sub = {"version": freeze.record.get("version"),
               "tests": [e for e in freeze.record.get("tests") or [] if str(e.get("path")) in kept],
               "files": [e for e in freeze.record.get("files") or [] if str(e.get("path")) in kept]}
        for moved in red_oracle_changes(tree.root, sub):
            out.append({"rule": "frozen-moved", "change": freeze.change.id, "task": freeze.task, "moved": moved})
        for ref in requirements(freeze):
            if section_digest(tree.root, ref) == MISSING:
                out.append({"rule": "ref-missing", "change": freeze.change.id, "task": freeze.task,
                            "requirement": ref})
    return out


def requirements(freeze: Freeze) -> list[str]:
    refs = freeze.meta.get("spec_refs") or []
    return [str(r).strip() for r in refs if isinstance(r, str) and r.strip()] if isinstance(refs, list) else []


def id_findings(tree: Tree) -> list[dict[str, Any]]:
    """R6: one directory per id, live and archived (an archive before 3.4 too)."""
    seen: dict[str, list[str]] = {}
    for cid, folder in receipts.change_dirs(tree.root):
        seen.setdefault(cid, []).append(receipts.rel_to(tree.root, folder))
    return [{"rule": "id-duplicate", "change": cid, "dirs": dirs} for cid, dirs in sorted(seen.items()) if len(dirs) > 1]


def journal_findings(tree: Tree) -> list[dict[str, Any]]:
    """R7: the journal of every Change is intact."""
    return [{"rule": "journal", "change": c.id, "dir": receipts.rel_to(tree.root, c.path),
             "errors": list(c.fold.chain_errors[:3])} for c in tree.changes if c.fold.chain_errors]


def static_findings(tree: Tree) -> list[dict[str, Any]]:
    """R1, R2, R5, R6, R7: digests of files and the records, no git and no run."""
    return [*journal_findings(tree), *id_findings(tree), *section_findings(tree), *freeze_findings(tree)]


# --- what came in: the description (section 3.1) ----------------------------------------------------------


def _git(root: Path, *args: str) -> str | None:
    import subprocess

    try:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def brought(tree: Tree, base: str | None) -> dict[str, Any] | None:
    """The Changes the merge brought: with `--base`, those whose directory `git diff <base>...HEAD` names (the rule
    the leash's range uses); without it, at a merge commit, those that came from its second parent. None without
    a merge and a base."""
    head = _git(tree.root, "rev-parse", "HEAD")
    if head is None:
        return None
    if base:
        names = _git(tree.root, "diff", "--name-only", f"{base}...HEAD")
    elif _git(tree.root, "rev-parse", "-q", "--verify", "HEAD^2") is not None:
        names = _git(tree.root, "diff", "--name-only", "HEAD^1", "HEAD")
    else:
        return None
    prefix = _git(tree.root, "rev-parse", "--show-prefix") or ""
    by_dir = {receipts.rel_to(tree.root, folder): cid for cid, folder in receipts.change_dirs(tree.root)}
    ids: list[str] = []
    for name in (names or "").splitlines():
        rel = name[len(prefix):] if prefix and name.startswith(prefix) else name
        for home in receipts.CHANGE_HOMES:
            if rel.startswith(home + "/"):
                folder = home + "/" + rel[len(home) + 1:].split("/", 1)[0]
                cid = by_dir.get(folder)
                if cid is not None and cid not in ids:
                    ids.append(cid)
    return {"commit": head, "base": base, "brought": ids}


# --- the call ----------------------------------------------------------------------------------------------


def judge(product_root: Path | str, *, base: str | None = None, write: bool = False) -> dict[str, Any]:
    """`deltafuse check`: the pins of every closed Change against the tree, and one run of the whole suite. The answer
    (`--json`, schema 1): `ok`, `exit` (0 green, 1 findings, 2 cannot judge), `findings`, `suite`, what the merge
    brought. *write* (not `--ci`): the record of the check of the tree, and on red the intake (on green the check's
    intake no Change took in goes)."""
    from deltafuse.core.lock import product_pin_errors
    from deltafuse.core.queue import QueueError, load_product_root

    try:
        root = load_product_root(Path(product_root).resolve())
    except QueueError as ex:
        return _cannot(Path(product_root), str(ex))
    pin = product_pin_errors(root)
    if pin:
        return _cannot(root, "the product's lock does not match: " + "; ".join(pin))
    tree = Tree(root)
    findings = static_findings(tree)
    suite: dict[str, Any] | None = None
    try:
        suite, found = suite_findings(tree)
    except CannotJudge as ex:
        return _cannot(root, str(ex), tree=tree, findings=findings)
    findings += found
    merge = brought(tree, base)
    code = EXIT_RED if findings else EXIT_GREEN
    data = {"schema_version": 1, "ok": code == EXIT_GREEN, "exit": code, "head": _git(root, "rev-parse", "HEAD"),
            "base": base, "merge": merge, "closed": len(tree.closed), "legacy": tree.legacy, "suite": suite,
            "findings": findings, "intake": None, "root": str(root)}
    if write:
        key = tree_key(root)  # the tree judged: the check's own intake is not in it
        if code == EXIT_RED:
            data["intake"] = write_intake(root, data)
        else:
            remove_intakes(root)
        data["record"] = receipts.rel_to(root, p) if (p := write_record(root, data, key=key)) else None
    return data


def _cannot(root: Path, why: str, *, tree: Tree | None = None, findings: list[dict[str, Any]] | None = None
            ) -> dict[str, Any]:
    return {"schema_version": 1, "ok": False, "exit": EXIT_CANNOT, "error": why, "head": None, "base": None,
            "merge": None, "closed": len(tree.closed) if tree else 0, "legacy": tree.legacy if tree else 0,
            "suite": None, "findings": list(findings or []), "root": str(root)}


def _short(digest: Any) -> str:
    text = str(digest)
    return text.split(":", 1)[-1][:8] if text not in ("removed", "missing", "deleted") else text


def render(data: dict[str, Any]) -> str:
    """The text of `check` (CI, the human): a line per finding, then the verdict."""
    lines: list[str] = []
    for f in data.get("findings") or []:
        rule = f.get("rule")
        if rule == "section":
            heads_text = ", ".join(f"{h['by']} accepted {_short(h['digest'])}" for h in f.get("heads") or [])
            why = "two acts did not see each other" if len(f.get("heads") or []) > 1 else "the disk is not its text"
            lines.append(f"check: section {f['section']}: on disk {_short(f['disk'])}; {why}: {heads_text} - accept "
                         f"the text (deltafuse decide . --allow {f['section'].split('#', 1)[0]} --note \"<why>\") or "
                         "change it in a Change")
        elif rule == "frozen-moved":
            lines.append(f"check: frozen-moved {f['change']} {f['task']}: {f['moved']} - restore it, or the human "
                         "allows the file (deltafuse decide . --allow <file> --note \"<why>\")")
        elif rule in ("frozen-failed", "frozen-absent"):
            where = f" ({f.get('red')}, {f.get('frame')})" if f.get("frame") or f.get("red") else ""
            reqs = ", ".join(f.get("requirements") or []) or "no requirement"
            lines.append(f"check: {rule} {f['change']} {f['task']} {f['test']}{where} delivers {reqs}")
        elif rule == "suite-failed":
            where = f" ({f.get('red')}, {f.get('frame')})" if f.get("frame") or f.get("red") else ""
            lines.append(f"check: suite-failed {f['test']}{where}: no closed Change froze it")
        elif rule == "ref-missing":
            lines.append(f"check: ref-missing {f['change']} {f['task']} delivers {f['requirement']}, which the "
                         "specification no longer holds, while its frozen test stands")
        elif rule == "id-duplicate":
            lines.append(f"check: id-duplicate {f['change']}: {len(f['dirs'])} directories carry it: "
                         + ", ".join(f["dirs"]))
        elif rule == "journal":
            lines.append(f"check: journal {f['change']} ({f['dir']}) is damaged: " + "; ".join(f["errors"]))
    merge = data.get("merge") or {}
    if merge.get("brought"):
        lines.append(f"check: {'range ' + str(merge.get('base'))[:7] + '..' if merge.get('base') else 'merge '}"
                     f"{str(merge.get('commit'))[:7]} brought " + ", ".join(merge["brought"]))
    if data.get("exit") == EXIT_CANNOT:
        lines.append(f"check: cannot judge - {data.get('error')}")
        return "\n".join(lines)
    suite = data.get("suite")
    run = (f"; suite {suite.get('passed', 0)} passed, {suite.get('failed', 0)} failed" if suite else "; no suite run")
    legacy = f" (legacy: {data['legacy']})" if data.get("legacy") else ""
    count = len(data.get("findings") or [])
    verdict = "green" if data.get("ok") else f"red - {count} finding{'s' if count != 1 else ''}"
    lines.append(f"check: {verdict} over {data.get('closed', 0)} closed Changes{legacy}{run}")
    if data.get("intake"):
        lines.append(f"check: intake {data['intake']} - `deltafuse next` proposes a bugfix Change for it")
    return "\n".join(lines)


# --- the run: R3, R4 ------------------------------------------------------------------------------------


def suite_findings(tree: Tree) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """One run of `workflow.tests.suite` through the Core's runner (the classifier of П3). R3: every frozen test no
    act replaced is in the report and passed - named by its Change, task and requirements. R4: the rest of the suite
    passed, but for the Red tests of live tasks without a Green (`lagging_reds`, as `expected_failures` reads them).
    Raises CannotJudge without `workflow.tests` while a test is frozen, and on a blocked run."""
    from deltafuse.core import test_runs
    from deltafuse.core.fsm import task_test_ids

    templates = test_runs.load(tree.root)
    pinned = [f for f in freezes(tree) if standing_files(tree, f)]
    if templates is None or not templates.runs_tests:
        if pinned:
            raise CannotJudge("the closed Changes froze tests and the product has no `workflow.tests` to run them "
                              "with (the human's templates in .deltafuse/config.yaml)")
        return None, []
    timeout = int(templates.timeout or test_runs.BASELINE_TIMEOUT)
    got = test_runs.run(tree.root, list(templates.suite), templates, timeout=timeout, label="check")
    if got.timed_out:
        raise CannotJudge(test_runs.timeout_message(timeout, templates, None))
    if not got.reported:
        raise CannotJudge(f"the suite left no JUnit report; it exited {got.exit_code}: {got.log[-300:] or 'no output'}")
    expected: set[str] = set()
    for change in tree.live:
        expected |= test_runs.lagging_reds(change.path, tree.root)
    kind = str(templates.kind)
    found: list[dict[str, Any]] = []
    judged: set[str] = set()
    for freeze in pinned:
        gone = [rel for rel in freeze.files if rel not in standing_files(tree, freeze)]
        for test in sorted(task_test_ids(freeze.change.path, freeze.task)):
            if gone and test_runs.in_files(test, gone, kind, tree.root):
                continue
            judged.add(test)
            case = got.cases.get(test)
            row: dict[str, Any] = {"change": freeze.change.id, "task": freeze.task, "test": test,
                                   "requirements": requirements(freeze)}
            if case is None or case.red in ("absent", "not-run"):
                found.append({"rule": "frozen-absent", **row})
            elif case.red != "passed":
                found.append({"rule": "frozen-failed", **row, **_case(case)})
    for test, case in sorted(got.cases.items()):
        if case.red in ("passed", "skipped") or test in judged or test in expected:
            continue
        found.append({"rule": "suite-failed", "test": test, **_case(case)})
    suite = {"result": "failed" if found else "passed", "passed": len(got.ids("passed")),
             "failed": len([c for c in got.cases.values() if c.red not in ("passed", "skipped")]),
             "expected": sorted(t for t in expected if t in got.cases and got.cases[t].red != "passed"),
             "tests_digest": templates.digest}
    return suite, found


def _case(case: Any) -> dict[str, Any]:
    record = case.as_record()
    return {k: record[k] for k in ("red", "type", "frame") if record.get(k)}


# --- the record of a check and the intake (section 3.5) ---------------------------------------------------

RECORD_DIR = ".deltafuse/tmp/check"
INTAKE_PREFIX = "docs/intake/check-"
# What the key of the tree leaves out: what `check` itself writes, the product's mutation lock (held while `done`
# closes a Change and writes the record), and the bench's command journal.
_UNKEYED = (f":(exclude){INTAKE_PREFIX}*", ":(exclude).deltafuse/locks", ":(exclude).deltafuse/bench-journal.jsonl")


def tree_key(product_root: Path | str) -> str | None:
    """The git tree of the working tree as it is - committed or not, untracked files too, `.gitignore` kept - without
    the check's own intake: what a check judged, and what `next` asks it for. None without git."""
    import os
    import shutil
    import subprocess
    import tempfile

    root = Path(product_root)
    index = _git(root, "rev-parse", "--path-format=absolute", "--git-path", "index")
    if index is None:
        return None
    with tempfile.TemporaryDirectory(prefix="deltafuse-check-") as tmp:
        scratch = Path(tmp) / "index"
        if Path(index).is_file():
            shutil.copyfile(index, scratch)  # its stat cache: only changed files are hashed again
        env = {**os.environ, "GIT_INDEX_FILE": str(scratch)}

        def git(*args: str) -> str | None:
            try:
                done = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, check=False)
            except OSError:
                return None
            return done.stdout.strip() if done.returncode == 0 else None

        if git("add", "-A", "--", ".", *_UNKEYED) is None:
            return None
        git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", f"{INTAKE_PREFIX}*", ".deltafuse/locks")
        return git("write-tree")


def record_path(product_root: Path | str, key: str) -> Path:
    return Path(product_root) / RECORD_DIR / f"{key}.yaml"


def record_of(product_root: Path | str, key: str | None = None) -> dict[str, Any] | None:
    """The record of the check of this tree (the working tree's by default); None when it was not checked."""
    key = key if key is not None else tree_key(product_root)
    if key is None:
        return None
    data = _mapping(record_path(product_root, key))
    return data or None


def write_record(product_root: Path | str, data: dict[str, Any], *, key: str | None = None,
                 how: str = "check") -> Path | None:
    """`.deltafuse/tmp/check/<tree>.yaml`: the tree, the templates' digest, the verdict, the findings."""
    from deltafuse.core.artifact_storage import atomic_write
    from deltafuse.core.test_runs import load

    root = Path(product_root)
    key = key if key is not None else tree_key(root)
    if key is None:
        return None
    templates = load(root)
    record = {"tree": key, "head": data.get("head"), "how": how, "exit": data.get("exit"),
              "tests_digest": templates.digest if templates is not None else None,
              "ts": receipts.utc_now(), "findings": data.get("findings") or [], "intake": data.get("intake")}
    path = record_path(root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, yaml.safe_dump(record, sort_keys=False, allow_unicode=True).encode("utf-8"))
    return path


def check_intakes(product_root: Path | str) -> list[str]:
    """The check's intake files no Change took in yet (one per product)."""
    from deltafuse.core.queue import _consumed_intake_refs

    root = Path(product_root)
    taken = _consumed_intake_refs(root)
    return sorted(rel for path in (root / "docs" / "intake").glob("check-*.md")
                  if (rel := path.relative_to(root).as_posix()) not in taken)


def write_intake(product_root: Path | str, data: dict[str, Any]) -> str:
    """`docs/intake/check-<yyyymmdd>-<head7>.md`: what the merge brought, what broke, the Changes and requirements,
    the ways out. It replaces a check intake no Change took in; `next` proposes a bugfix Change for it."""
    from datetime import datetime, timezone

    root = Path(product_root)
    for rel in check_intakes(root):
        (root / rel).unlink()
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    rel = f"{INTAKE_PREFIX}{day}-{str(data.get('head') or 'nohead')[:7]}.md"
    meta = {"source": "check", "intent": "bugfix", "head": data.get("head"), "merge": data.get("merge"),
            "findings": data.get("findings") or []}
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True) + "---\n\n"
                      + intake_prose(data)).encode("utf-8"))
    return rel


def remove_intakes(product_root: Path | str) -> list[str]:
    """A green check removes the check intake no Change took in: its findings no longer stand."""
    root = Path(product_root)
    gone = check_intakes(root)
    for rel in gone:
        (root / rel).unlink()
    return gone


def intake_prose(data: dict[str, Any]) -> str:
    merge = data.get("merge") or {}
    lines = ["# The tree no longer holds what closed Changes pinned", ""]
    if merge.get("brought"):
        lines.append(f"The merge {str(merge.get('commit'))[:7]} brought " + ", ".join(merge["brought"]) + ".")
    else:
        lines.append(f"`deltafuse check` on {str(data.get('head') or 'the working tree')[:7]} found it.")
    lines += ["", "## What broke", ""]
    lines += [f"- {line[len('check: '):]}" for line in render({**data, "intake": None}).splitlines()
              if line.startswith("check: ") and not line.startswith(("check: red", "check: green", "check: merge",
                                                                      "check: range"))]
    lines += ["", "## Ways out", "",
              "- A test of a closed Change fails or moved: a bugfix Change makes the product hold it again; a Change "
              "that must change the test names its file (the human sees it in the plan); or the human allows the "
              "file (`deltafuse decide . --allow <file> --note \"<why>\"`), which takes the pin off.",
              "- A section of the specification has two heads or another text: if the merged text is right, the "
              "human allows the file (`deltafuse decide . --allow <file> --note \"<why>\"`); if it is wrong, a "
              "Change changes the section and the human accepts it - that verdict sees both heads.",
              "- A task guards a requirement the specification no longer holds: a Change that removes the test.",
              "- One id on two Changes: the human closes one copy (`deltafuse decide <change-dir> --close "
              "--status duplicate --note \"<the other>\"`) and the Worker opens it again.", "",
              "## Provenance", "", "Written by `deltafuse check` (3.4 П6)."]
    return "\n".join(lines) + "\n"


# --- what `next` asks, and what closing a Change writes (section 3.5) ---------------------------------------


def check_needed(product_root: Path | str) -> bool:
    """`product.check`: a closed Change is in the tree and the tree as it is has no record of a check (git only)."""
    root = Path(product_root)
    archive = root / receipts.CHANGE_HOMES[1]
    if not any(archive.glob(f"*/{receipts.JOURNAL}")):
        return False
    key = tree_key(root)
    return key is not None and record_of(root, key) is None


def intake_intent(product_root: Path | str, rel: str) -> str | None:
    """The `intent` an intake source's frontmatter names (the check's intake: `bugfix`) - a label for the Change."""
    from deltafuse.core.frontmatter import FrontmatterParseError, parse_frontmatter

    try:
        meta, _ = parse_frontmatter((Path(product_root) / rel).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, FrontmatterParseError):
        return None
    intent = meta.get("intent") if isinstance(meta, dict) else None
    return intent if isinstance(intent, str) and intent.strip() else None


def cited_failures(change_dir: Path | str) -> set[str]:
    """The tests a check intake the Change's request cites found failing: the "before" of a bugfix opened from a red
    check is red by them - the baseline run expects them, and every later run asks them to pass."""
    from deltafuse.core.frontmatter import FrontmatterParseError, parse_frontmatter
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.model import request_sources

    change_dir = Path(change_dir)
    out: set[str] = set()
    sources = [s for s in request_sources(change_dir) if s.replace("\\", "/").startswith(INTAKE_PREFIX)]
    if not sources:
        return out
    root = find_repo_root(change_dir)
    for rel in sources:
        for base in (root, root / "docs" / "archive" / "intake"):
            path = base / rel if base == root else base / rel.replace("\\", "/")[len("docs/intake/"):]
            try:
                meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, FrontmatterParseError):
                continue
            for finding in (meta or {}).get("findings") or []:
                if isinstance(finding, dict) and finding.get("rule") in ("frozen-failed", "frozen-absent",
                                                                          "suite-failed"):
                    out.add(str(finding.get("test")))
            break
    return out


def record_at_close(product_root: Path | str, change_dir: Path | str) -> Path | None:
    """`done` closed a converged Change: the check of the tree is written without a second run when the tree is the
    one its `converged` suite ran on and passed, every test a closed Change froze passed there, and the static part
    is green. Otherwise nothing: the next `next` asks for `check`."""
    from deltafuse.core import test_runs
    from deltafuse.core.fsm import task_test_ids

    root = Path(product_root)
    key = tree_key(root)
    if key is None:
        return None
    tree = Tree(root)
    findings = static_findings(tree)
    if findings:
        return None
    templates = test_runs.load(root)
    pinned = [f for f in freezes(tree) if standing_files(tree, f)]
    suite: dict[str, Any] | None = None
    if templates is not None and templates.runs_tests:
        record = test_runs.suite_record(change_dir, root, templates)
        if record is None or record.get("result") != "passed":
            return None
        passed = {str(t) for t in ((record.get("tests") or {}).get("passed") or [])}
        kind = str(templates.kind)
        for freeze in pinned:
            gone = [rel for rel in freeze.files if rel not in standing_files(tree, freeze)]
            for test in task_test_ids(freeze.change.path, freeze.task):
                if test not in passed and not (gone and test_runs.in_files(test, gone, kind, root)):
                    return None
        suite = {"result": "passed", "passed": len(passed), "failed": 0, "expected": [], "of": "converged"}
    elif pinned:
        return None
    data = {"exit": EXIT_GREEN, "head": _git(root, "rev-parse", "HEAD"), "findings": [], "suite": suite}
    return write_record(root, data, key=key, how="close")
