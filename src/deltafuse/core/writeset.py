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
* ``tests`` - the code roots: a path under one of them is in the set when it is on the test side
  (`product_layout.is_test`);
* ``spec`` - the specification files that differ between the `tree.spec` of the `intake` and the
  `specified` records, and those of the Change's difference;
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

import fnmatch

from deltafuse.core.context import (
    DEFAULT_CHANGE_ROUTE,
    code_write_globs,
    configured_code_roots,
    load_change_route,
    matches_contract_globs,
    phase_write_globs,
    posix_relpath,
    product_root_of,
)
from deltafuse.core.frontmatter import iter_frontmatter
from deltafuse.core.layout import product_path_error
from deltafuse.core.model import change_files
from deltafuse.core.product_layout import glob_literal_dirs, product_layout

SPEC_GLOB = "docs/spec/**"
FIELDS = ("paths", "tests", "spec", "unowned")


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
    return {"initial": True, "paths": [], "tests": [], "spec": [SPEC_GLOB], "unowned": []}


# --- computing the set -----------------------------------------------------------------------------


def _task_lists(meta: dict[str, Any]) -> list[str]:
    return [p for p in meta.get("allowed_paths") or [] if isinstance(p, str) and product_path_error(p) is None]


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
    """The specification files Specify changed (the `spec` manifests of `intake` and `specified`), and those of
    the Change's difference - taken from `new` (3.4 П4), so an edit made during Intake is the Change's too."""
    from deltafuse.core import manifest
    from deltafuse.core.spec_acceptance import difference

    specified = held.get("specified")
    if specified is None:
        return []
    out = {ref.split("#", 1)[0] for ref in difference(change_dir) or {}}
    then = ((held.get("intake") or {}).get("tree") or {}).get("spec")
    now = (specified.get("tree") or {}).get("spec")
    if now and then != now:
        before = manifest.load(change_dir, then) if then else {}
        after = manifest.load(change_dir, now)
        if after is not None:
            out.update(manifest.diff(before or {}, after))
    return sorted(out)


def compute(change_dir: Path | str, *, held: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The set of the Change as its tasks and records say now (the `decomposed` gate records it)."""
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.gates import fold

    change_dir = Path(change_dir).resolve()
    root = find_repo_root(change_dir)
    if held is None:
        held = fold(change_dir).held
    paths: list[str] = []
    for meta in live_task_meta(change_dir).values():
        paths += _task_lists(meta)
    paths = sorted(_unique(paths))
    layout = product_layout(root)
    out: dict[str, Any] = {
        "paths": paths,
        "tests": list(layout.code_roots),
        "spec": _spec_files(change_dir, held),
        "unowned": unowned(root, paths),
    }
    existing = _existing_tests(change_dir, root, paths)
    if existing:
        out["existing_tests"] = existing
    out["digest"] = digest_of(out)
    return out


def _existing_tests(change_dir: Path, root: Path, paths: list[str]) -> list[str]:
    """3.4 П5 (section 2.10, A-3): the test files there before the Change that a task names literally - each is a
    behaviour the human accepted, so the `plan` gate shows it whatever `workflow.human_gates` says. A test file
    this Change's Red wrote is not one."""
    from deltafuse.core.test_runs import named_test_files, red_test_files

    named = named_test_files(change_dir, root)
    own = red_test_files(change_dir)
    return sorted(rel for rel in named if rel in paths and (root / rel).is_file() and rel not in own)


def standing(held: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The set a Change's records hold: the standing `decomposed` record's, else the initial one."""
    record = held.get("decomposed")
    found = (record or {}).get("act", {}).get("write_set") if record is not None else None
    return dict(found) if isinstance(found, dict) else initial()


def standing_of(change_dir: Path | str) -> dict[str, Any]:
    from deltafuse.core.gates import fold

    return standing(fold(change_dir).held)


def _meets(a: str, b: str) -> bool:
    return a == b or matches_contract_globs(a, [b]) or matches_contract_globs(b, [a])


def overlaps(product_root: Path | str, change_dir: Path | str, write_set: dict[str, Any]) -> dict[str, list[str]]:
    """Change id -> the entries of ``paths`` this set shares with the standing set of another live Change
    in the tree (decision 4: shown, not refused - a shared `pom.xml` is ordinary)."""
    from deltafuse.core.receipts import change_dirs

    mine = [p for p in write_set.get("paths") or [] if isinstance(p, str)]
    own = Path(change_dir).resolve()
    out: dict[str, list[str]] = {}
    for cid, other in sorted(change_dirs(product_root, archived=False)):
        if Path(other).resolve() == own:
            continue
        theirs = [p for p in standing_of(other).get("paths") or [] if isinstance(p, str)]
        shared = sorted({p for p in mine for q in theirs if _meets(p, q)})
        if shared:
            out[cid] = shared
    return out


def outside_code_roots(product_root: Path | str, write_set: dict[str, Any]) -> list[str]:
    """The files on disk the set's ``paths`` name outside the code roots (`pom.xml`): the manifest's
    `code` section holds them too, so phases and the declared copies see them (П1 leftover)."""
    from deltafuse.core.product_layout import BOOKKEEPING_PREFIXES

    layout = product_layout(product_root)
    found: set[str] = set()
    for entry in write_set.get("paths") or []:
        if not isinstance(entry, str) or layout.is_code(entry):
            continue  # inside the code roots: the section holds it anyway
        for rel in layout.glob(entry):
            if not layout.is_code(rel) and not rel.startswith(BOOKKEEPING_PREFIXES):
                found.add(rel)
    return sorted(found)


def outside_code_roots_of(product_root: Path | str, change_dir: Path | str | None) -> list[str]:
    if change_dir is None or not (Path(change_dir) / "change.yaml").is_file():
        return []
    return outside_code_roots(product_root, standing_of(change_dir))


# --- what the set covers ---------------------------------------------------------------------------


def covers(write_set: dict[str, Any], rel: str, *, product_root: Path | str | None,
           homes: Iterable[str] = ()) -> bool:
    """Whether *rel* is in the set: under the Change's own directory (``homes``: its live one and, once
    archived, the archive), a path or glob of ``paths``, a test under a code root, or a ``spec`` file."""
    rel = posix_relpath(str(rel).replace("\\", "/"))
    for home in homes:
        home = posix_relpath(home).rstrip("/")
        if home and rel.startswith(home + "/"):
            return True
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
    declares no `code_roots`. A test is not judged by ownership, so it is never named here."""
    from deltafuse.core.ownership import capability_code_roots

    roots = capability_code_roots(product_root)
    layout = product_layout(product_root)
    return sorted(p for p in _unique(paths) if not layout.is_test(p) and not owners_of(p, roots))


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
    layout = product_layout(find_repo_root(change_dir))
    errors: list[str] = []
    for entry in ws.get("paths") or []:
        if layout.is_test(entry):
            continue  # tests are not judged by ownership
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
            "routing is wrong: raise it with `deltafuse issue <change-dir> --note \"<why>\"`, and the human returns "
            "the Change to Analyze"
        )
    return errors



# --- the tasks' bounds (`decomposed.bounds`, moved from the leash) -----------------------------------


def _segments_match(path: list[str], glob: list[str]) -> bool:
    if not glob:
        return not path
    if glob[0] == "**":
        # A trailing `**` is everything below (at least one segment); elsewhere, any depth.
        if len(glob) == 1:
            return bool(path)
        return any(_segments_match(path[skip:], glob[1:]) for skip in range(len(path) + 1))
    return bool(path) and fnmatch.fnmatchcase(path[0], glob[0]) and _segments_match(path[1:], glob[1:])



def capability_roots(product_root: Path | None) -> tuple[str, ...]:
    """What a task may write when its slice names no bounds (DF3-006): the code roots
    (`workflow.code_roots` when set, else src/** and tests/**; see code_write_globs) and
    the specification."""
    return code_write_globs(product_root) + ("docs/spec/**",)


def _glob_covers(task_glob: str, slice_glob: str) -> bool:
    """True when task_glob is bounded by slice_glob (path-prefix semantics)."""
    norm = lambda g: g.replace("\\", "/").strip().lstrip("/")
    task, sl = norm(task_glob), norm(slice_glob)
    if any(ch in sl for ch in "*?["):
        # A bound with a wildcard segment (`workflow.code_roots: ["*/src/**"]`) is matched segment by
        # segment; it was compared as text, and `svc/src/x.py` read as outside `*/src/**`.
        path = task[:-3] if task.endswith("/**") else task
        parts = path.split("/")
        return _segments_match(parts, sl.split("/")) or (
            sl.endswith("/**") and _segments_match(parts, sl[:-3].split("/"))
        )
    if sl.endswith("/**"):
        base = sl[:-3]
        return task == base or task.startswith(base + "/")  # task == sl starts with base + "/"
    return task == sl


def task_envelope_errors(change_path: Path) -> list[str]:
    """SEC-04 / DF3-006: task allowed_paths stay inside the capability-catalog roots and what the
    route writes. A task cannot widen its write envelope by editing YAML."""
    tasks_dir = change_path / "tasks"
    if not tasks_dir.is_dir():
        return []
    # A task is bounded by the capability roots
    # plus what the Change's route may write in Declare and Implement. The
    # roots alone (src, tests, docs/spec) never cover an ops route's
    # deploy/**, docs/ops/**, ops/**: every ops task was blocked, and the slice
    # that could widen it is outside the decompose envelope. The route's own
    # write globs are already the widest envelope it has.
    route, _ = load_change_route(change_path)
    product_root = product_root_of(change_path)
    route_globs = [
        glob
        for phase in ("declare", "implement")
        for glob in phase_write_globs(phase, route or DEFAULT_CHANGE_ROUTE, product_root)
        if not glob.replace("\\", "/").startswith("docs/changes")
    ]
    default_bounds = list(dict.fromkeys(list(capability_roots(product_root)) + route_globs))

    errors: list[str] = []
    for tf, meta in iter_frontmatter(tasks_dir):
        tid = str(meta.get("id") or tf.stem)
        bounds = default_bounds
        for field in ("allowed_paths",):
            for raw in meta.get(field) or []:
                problem = product_path_error(raw)
                if problem is not None:
                    # FW-8: `src/../.deltafuse/gate-password.yaml` begins with `src/` and was
                    # taken as a path under `src/**`.
                    errors.append(f"Task {tid}: {field} {problem}")
        for raw in meta.get("allowed_paths") or []:
            task_glob = str(raw)
            if product_path_error(raw) is not None:
                continue
            if not any(_glob_covers(task_glob, g) for g in bounds):
                # The bound, not a field name: slices carry no target_paths in
                # the schema, so "escapes target_paths" named nothing the
                # Worker could see or change (roadmap item 4, box B).
                errors.append(
                    f"Task {tid}: allowed_paths '{task_glob}' is outside what this Change may "
                    f"write; use paths under {', '.join(bounds)}"
                )
    return errors


def unreachable_green_errors(change_path: Path) -> list[str]:
    """A task that promises a requirement delta must be able to turn its Red green.

    Reference run ref-m03-345 (qwen3.8-27b, M03, 2026-10-07): Decompose split "write the
    tests" (TASK-001, allowed_paths tests/ only, src/** forbidden) from "implement" (TASK-002,
    depending on TASK-001). TASK-001's Red could never pass inside its own envelope, and it ran
    first: the reference proved it and halted. An older run (c336b-m01) closed the same split
    only by writing src/ outside the task's allowed_paths. A delta task that may change no
    product file is fine only after a task that may - so it must depend on one.
    """
    route, _ = load_change_route(change_path)
    if (route or DEFAULT_CHANGE_ROUTE) != "code":
        return []
    tasks_dir = change_path / "tasks"
    if not tasks_dir.is_dir():
        return []
    product_root = product_root_of(change_path)
    roots = configured_code_roots(product_root)
    if roots:
        # A module keeps code and tests under one root (svc/src/**): the root is the product.
        product_globs = list(roots)
    else:
        declare = set(phase_write_globs("declare", "code"))
        product_globs = [
            g for g in phase_write_globs("implement", "code")
            if g not in declare and not g.replace("\\", "/").startswith("docs/")
        ]
    tasks = {str(meta.get("id") or tf.stem): meta for tf, meta in iter_frontmatter(tasks_dir)}
    from deltafuse.core.gates import closed_tasks

    closed = closed_tasks(change_path)

    def owns_product(tid: str) -> bool:
        paths = [str(p) for p in tasks.get(tid, {}).get("allowed_paths") or []]
        return any(_glob_covers(p, g) for p in paths for g in product_globs)

    def depends_on_product(tid: str) -> bool:
        seen: set[str] = set()
        todo = [str(d) for d in tasks.get(tid, {}).get("depends_on") or []]
        while todo:
            dep = todo.pop()
            if dep in seen or dep not in tasks:
                continue
            seen.add(dep)
            if owns_product(dep):
                return True
            todo.extend(str(d) for d in tasks[dep].get("depends_on") or [])
        return False

    errors: list[str] = []
    for tid, meta in tasks.items():
        delta = str(meta.get("requirement_delta") or "").strip().lower()
        if delta in {"", "none"} or tid in closed:
            continue
        if owns_product(tid) or depends_on_product(tid):
            continue
        paths = [str(p) for p in meta.get("allowed_paths") or []]
        errors.append(
            f"Task {tid} promises requirement_delta '{delta}' but may change no product file "
            f"(allowed_paths {paths}) and depends on no task that may: its Red tests could never "
            "turn Green. Give it the product paths its tests need, merge it with the task that "
            "changes the product, or make it depend on that task"
        )
    return errors


# --- phases at the gates (section 6): the difference of manifests since the step began -------------

# What each step writes in its Change's own directory (besides the Core's own files and what a record
# of the Core vouches for - the Writer's artifacts, `decide`'s moves).
# The places of the kinds each step writes come from the model (core/model.py: `until`, `place`).
PHASE_CHANGE_FILES: dict[str, tuple[str, ...]] = {
    **{gate: change_files(gate) for gate in ("intake", "analyzed", "specified", "decomposed")},
    # 3.4 П3 (owner's decision 7): a docs/ops task's check file is written in Declare, then frozen by its Red.
    "declared": ("evidence/red/**", "checks/**"),
    "implemented": ("evidence/green/**",),
    "converged": ("evidence/verification/**",),
}
# Written by the Core in any step: the whole suite's records (3.4 П3) come from `done` at a gate and from
# `evidence --phase suite` on request, whatever the step - never the Worker's write.
CORE_CHANGE_FILES = ("change.yaml", "coverage.yaml", "evidence/suite/**")
# The gates whose step writes product code of its set (Declare its tests and stubs, Implement the rest),
# and the one whose step writes the specification.
CODE_GATES = frozenset({"declared", "implemented"})
SPEC_GATES = frozenset({"specified"})


def step_boundary(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Where the current step began: the newest `gate` record, or `decide` record that voids gates."""
    from deltafuse.core.gates import void_from_of

    for row in reversed(rows):
        if row.get("kind") == "gate" or void_from_of(row) is not None:
            return row
    return None


def changed_since_boundary(product_root: Path | str, change_dir: Path | str,
                           rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Section -> the paths whose content differs between the boundary record's `tree` and the disk now
    (core/manifest.py; no git). Before any boundary only the Change's own directory is compared, with
    nothing; a section whose recorded manifest does not rebuild is left out."""
    from deltafuse.core import manifest

    boundary = step_boundary(rows)
    tree = (boundary or {}).get("tree") or {}
    now = manifest.compute(product_root, change_dir)
    out: dict[str, list[str]] = {}
    for section in manifest.SECTIONS:
        if boundary is None:
            if section != "change":
                continue
            old: dict[str, str] | None = {}
        elif not tree.get(section):
            continue
        else:
            old = manifest.load(change_dir, tree[section])
        if old is None:
            continue
        out[section] = sorted(manifest.diff(old, now[section]))
    return out


def boundary_entries(change_dir: Path | str, rows: list[dict[str, Any]]) -> dict[str, str]:
    """Path -> digest of every file the boundary record's manifests hold (the step as it began); {} before one."""
    from deltafuse.core import manifest

    tree = (step_boundary(rows) or {}).get("tree") or {}
    out: dict[str, str] = {}
    for section in manifest.SECTIONS:
        if tree.get(section):
            out.update(manifest.load(change_dir, tree[section]) or {})
    return out


def _in_change(tail: str, globs: Iterable[str]) -> bool:
    return any(_segments_match(tail.split("/"), glob.split("/")) for glob in globs)


def phase_errors(change_dir: Path | str, gate: str, *, rows: list[dict[str, Any]],
                 held: dict[str, dict[str, Any]], baseline: str = "draft") -> list[str]:
    """`<gate>.phase`: what changed since the step began, among the paths of the Change's own standing
    set and directory, is what this step writes (section 6.1). Paths of other Changes' sets are their
    gates' to judge, paths in no set the scope's; bytes a record of the Core vouches for (the Writer,
    `decide`, the human's allowance, `init`) are not judged. While `project.baseline` is draft the
    specification is not judged either (Bootstrap)."""
    from deltafuse.core import receipts
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.gates import GATE_STEP
    from deltafuse.core.leash import vouched_path

    change_dir = Path(change_dir).resolve()
    root = find_repo_root(change_dir)
    home = change_dir.relative_to(Path(root).resolve()).as_posix()
    ws = standing(held)
    changes = changed_since_boundary(root, change_dir, rows)
    found = boundary_entries(change_dir, rows)

    def at_boundary(rel: str, digest: str) -> bool:
        # 3.4 П11: an `init` record vouches for what it saw (`was`) - here, the file as the step found it.
        return found.get(rel) is None if digest == receipts.DELETED else found.get(rel) == digest

    vouched = receipts.vouched(root, base_holds=at_boundary)
    step = GATE_STEP[gate]
    allowed = PHASE_CHANGE_FILES[gate] + CORE_CHANGE_FILES
    errors: list[str] = []
    for section, paths in changes.items():
        for rel in paths:
            if section == "change":
                if _in_change(rel[len(home) + 1:], allowed):
                    continue
            elif not covers(ws, rel, product_root=root):
                continue  # another Change's, or no Change's: the scope judges it
            elif section == "spec" and (baseline != "accepted" or gate in SPEC_GATES):
                continue
            elif section == "code" and gate in CODE_GATES:
                continue
            if vouched_path(root, rel, head=None, vouched=vouched):
                continue
            errors.append(
                f"phase: '{rel}' changed in the {step} step, which does not write it; restore it with "
                f"its content as the step found it, or have the human allow it "
                f"(`deltafuse decide <product-root> --allow {rel} --note \"<why>\"`)"
            )
    return errors


def phase_changed_paths(product_root: Path | str, change_dir: Path | str) -> list[str]:
    """The product paths of the Change's own set that changed since its step began (code and
    specification sections): what an evidence record names as `changed_paths` (section 6.3) - a test
    committed mid-Declare among them, which `git diff HEAD` lost."""
    from deltafuse.core.gates import fold

    state = fold(change_dir)
    changes = changed_since_boundary(product_root, change_dir, state.rows)
    ws = standing(state.held)
    return sorted(
        rel for section in ("code", "spec") for rel in changes.get(section, [])
        if covers(ws, rel, product_root=product_root)
    )


__all__ = [
    "CODE_GATES", "PHASE_CHANGE_FILES", "SPEC_GATES", "changed_since_boundary", "phase_changed_paths",
    "phase_errors", "step_boundary",
    "FIELDS", "SPEC_GLOB", "capability_roots", "outside_code_roots", "outside_code_roots_of", "overlaps", "compute", "covers", "digest_of", "initial", "live_task_meta",
    "owners_of", "ownership_errors", "standing", "standing_of", "task_envelope_errors", "unowned",
    "unreachable_green_errors",
]
