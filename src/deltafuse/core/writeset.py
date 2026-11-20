"""A Change's write set: what it may change, computed by the Core when Decompose closes (3.4 П2).

Until 3.3 the leash rebuilt from git history which step of which Change could have written a path:
a chain of step envelopes from the base, tasks dated by the commit that recorded `decomposed`,
every commit of a step judged on its own. History is what people and git legitimately rewrite
(squash, revert, stash, merge, rebase), and each way of rewriting it became another rule
(3.4-leash.md).

Now the Core computes the set once, at the `decomposed` gate, and keeps it in that gate's record
(`act.write_set`). It is not named by the Worker:

* ``paths`` - the `allowed_paths` of the live tasks, as they are (literals and globs), without an
  entry the same task forbids;
* ``forbidden`` - what a task forbids and no live task names literally;
* ``tests`` - the code roots: a path under one of them is in the set when it is on the test side
  (`product_layout.is_test`);
* ``spec`` - the specification files that differ between the `tree.spec` of the `intake` and the
  `specified` records (empty when Specify was skipped);
* ``unowned`` - the entries of ``paths`` no capability of the catalog owns by its `code_roots`,
  shown to the human.

The Change's own directory is always in it. Before the `decomposed` record the set is the
*initial* one: the Change's directory and `docs/spec/**` - Intake, Analyze, Specify and Decompose
write no product code. The set changes only by a verdict of the human that voids the `decomposed`
record; editing a task's `allowed_paths` afterwards opens nothing.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from deltafuse.core.context import matches_contract_globs, path_is_listed, posix_relpath
from deltafuse.core.layout import product_path_error
from deltafuse.core.product_layout import glob_literal_dirs, product_layout

SPEC_GLOB = "docs/spec/**"
FIELDS = ("paths", "forbidden", "tests", "spec", "unowned")


def _unique(items: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for raw in items:
        if isinstance(raw, str) and raw.strip():
            rel = posix_relpath(raw.strip().replace("\\", "/"))
            if rel not in out:
                out.append(rel)
    return out


def digest_of(write_set: dict[str, Any]) -> str:
    """sha256 of the set's canonical JSON without `digest`: what the human's `plan` verdict names."""
    body = {k: v for k, v in write_set.items() if k != "digest"}
    data = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def initial() -> dict[str, Any]:
    """The set before Decompose closes: the Change's directory and the specification."""
    return {"initial": True, "paths": [], "forbidden": [], "tests": [], "spec": [SPEC_GLOB], "unowned": []}


# --- computing the set -----------------------------------------------------------------------------


def _task_lists(meta: dict[str, Any]) -> tuple[list[str], list[str]]:
    allowed = [p for p in meta.get("allowed_paths") or [] if isinstance(p, str) and product_path_error(p) is None]
    forbidden = [p for p in meta.get("forbidden_paths") or [] if isinstance(p, str)]
    return allowed, forbidden


def live_task_meta(change_dir: Path | str) -> dict[str, dict[str, Any]]:
    """Task id -> frontmatter of every task no verdict cancelled and no Red superseded."""
    from deltafuse.core.frontmatter import iter_frontmatter
    from deltafuse.core.gates import closed_tasks

    change_dir = Path(change_dir)
    closed = closed_tasks(change_dir)
    out: dict[str, dict[str, Any]] = {}
    for _, meta in iter_frontmatter(change_dir / "tasks"):
        tid = meta.get("id")
        if isinstance(tid, str) and tid not in closed:
            out[tid] = meta
    return out


def _spec_files(change_dir: Path, held: dict[str, dict[str, Any]]) -> list[str]:
    from deltafuse.core import manifest

    specified = held.get("specified")
    if specified is None or (specified.get("act") or {}).get("skipped"):
        return []
    then = ((held.get("intake") or {}).get("tree") or {}).get("spec")
    now = (specified.get("tree") or {}).get("spec")
    if not now or then == now:
        return []
    before = manifest.load(change_dir, then) if then else {}
    after = manifest.load(change_dir, now)
    if after is None:
        return []
    return sorted(manifest.diff(before or {}, after))


def compute(change_dir: Path | str, *, held: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The set of the Change as its tasks and records say now (the `decomposed` gate records it)."""
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.gates import fold

    change_dir = Path(change_dir).resolve()
    root = find_repo_root(change_dir)
    if held is None:
        held = fold(change_dir).held
    paths: list[str] = []
    forbidden: list[str] = []
    for meta in live_task_meta(change_dir).values():
        allowed, forbids = _task_lists(meta)
        paths += [p for p in allowed if not path_is_listed(p, forbids)]
        forbidden += forbids
    paths = sorted(_unique(paths))
    forbidden = sorted(f for f in _unique(forbidden) if f not in paths)
    layout = product_layout(root)
    out: dict[str, Any] = {
        "paths": paths,
        "forbidden": forbidden,
        "tests": list(layout.code_roots),
        "spec": _spec_files(change_dir, held),
        "unowned": unowned(root, paths),
    }
    out["digest"] = digest_of(out)
    return out


def standing(held: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The set a Change's records hold: the standing `decomposed` record's, else the initial one."""
    record = held.get("decomposed")
    found = (record or {}).get("act", {}).get("write_set") if record is not None else None
    return dict(found) if isinstance(found, dict) else initial()


def standing_of(change_dir: Path | str) -> dict[str, Any]:
    from deltafuse.core.gates import fold

    return standing(fold(change_dir).held)


# --- what the set covers ---------------------------------------------------------------------------


def covers(write_set: dict[str, Any], rel: str, *, product_root: Path | str | None,
           homes: Iterable[str] = ()) -> bool:
    """Whether *rel* is in the set: under the Change's own directory (``homes``: its live one and, once
    archived, the archive), a path or glob of ``paths``, a test under a code root, or a ``spec`` file -
    and, outside the Change's directory, not forbidden."""
    rel = posix_relpath(str(rel).replace("\\", "/"))
    for home in homes:
        home = posix_relpath(home).rstrip("/")
        if home and rel.startswith(home + "/"):
            return True
    if path_is_listed(rel, [str(p) for p in write_set.get("forbidden") or []]):
        return False
    if any(rel == p or matches_contract_globs(rel, [p]) for p in write_set.get("paths") or [] if isinstance(p, str)):
        return True
    if any(rel == p or matches_contract_globs(rel, [p]) for p in write_set.get("spec") or [] if isinstance(p, str)):
        return True
    roots = [r for r in write_set.get("tests") or [] if isinstance(r, str)]
    if roots and matches_contract_globs(rel, roots) and product_layout(product_root).is_test(rel):
        return True
    return False


# --- ownership (М2, P5 of report B) ------------------------------------------------------------------


def _entry_prefix(entry: str) -> tuple[str, bool]:
    """(the directory prefix a path or glob of ``paths`` lies under, whether it is a glob)."""
    entry = posix_relpath(entry)
    if any(ch in entry for ch in "*?["):
        literal = glob_literal_dirs(entry)
        return ("/".join(literal) + "/" if literal else ""), True
    return entry, False


def _overlaps(entry: str, root: str) -> bool:
    from deltafuse.core.ownership import root_owns, roots_overlap

    prefix, is_glob = _entry_prefix(entry)
    if not is_glob:
        return root_owns(root, prefix)
    return roots_overlap(prefix, root) if prefix else True


def _within(entry: str, root: str) -> bool:
    """The entry is wholly inside the root (a literal it owns, or a glob below it)."""
    from deltafuse.core.ownership import is_direct_root, root_owns

    prefix, is_glob = _entry_prefix(entry)
    if not is_glob:
        return root_owns(root, prefix)
    return bool(prefix) and not is_direct_root(root) and prefix.startswith(root)


def owners_of(entry: str, roots: dict[str, list[str]]) -> list[str]:
    return sorted(cap for cap, prefixes in roots.items() if any(_overlaps(entry, p) for p in prefixes))


def unowned(product_root: Path | str, paths: Iterable[str]) -> list[str]:
    """The entries no capability of the catalog owns (`pom.xml`); all of them when the catalog
    declares no `code_roots`."""
    from deltafuse.core.ownership import capability_code_roots

    roots = capability_code_roots(product_root)
    return sorted(p for p in _unique(paths) if not owners_of(p, roots))


def ownership_errors(change_dir: Path | str, write_set: dict[str, Any] | None = None) -> list[str]:
    """`decomposed.ownership`: an entry of ``paths`` that reaches into the code roots of a capability
    this Change does not route as primary, and is not wholly inside a primary one's.

    Related capabilities are read only; tests are not judged (a JVM test lies outside the main code
    roots); an unowned entry is allowed and shown. A catalog without code roots refuses nothing."""
    from deltafuse.core.analyze import routing_primary_capabilities
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.ownership import capability_code_roots

    change_dir = Path(change_dir).resolve()
    ws = write_set if write_set is not None else compute(change_dir)
    roots = capability_code_roots(find_repo_root(change_dir))
    if not roots:
        return []
    primary = set(routing_primary_capabilities(change_dir))
    errors: list[str] = []
    for entry in ws.get("paths") or []:
        found = owners_of(entry, roots)
        foreign = [cap for cap in found if cap not in primary]
        if not foreign:
            continue
        if any(_within(entry, root) for cap in found if cap in primary for root in roots[cap]):
            continue
        errors.append(
            f"allowed_paths '{entry}' reaches into the code of {', '.join(foreign)}, which this Change does not "
            f"route as its primary capability ({', '.join(sorted(primary)) or 'none'}); narrow the task's "
            "allowed_paths to the primary capability's code; when the Change really needs that code its "
            "routing is wrong, and only the human sends it back (P5's `return --to analyze`)"
        )
    return errors


__all__ = [
    "FIELDS", "SPEC_GLOB", "compute", "covers", "digest_of", "initial", "live_task_meta", "owners_of",
    "ownership_errors", "standing", "standing_of", "unowned",
]
