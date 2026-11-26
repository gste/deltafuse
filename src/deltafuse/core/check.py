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


def judge(product_root: Path | str, *, base: str | None = None) -> dict[str, Any]:
    """`deltafuse check`: the pins of every closed Change against the tree, and one run of the whole suite. The answer
    (`--json`, schema 1): `ok`, `exit` (0 green, 1 findings, 2 cannot judge), `findings`, `suite`, what the merge
    brought."""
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
    return {"schema_version": 1, "ok": code == EXIT_GREEN, "exit": code, "head": _git(root, "rev-parse", "HEAD"),
            "base": base, "merge": merge, "closed": len(tree.closed), "legacy": tree.legacy, "suite": suite,
            "findings": findings, "root": str(root)}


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
