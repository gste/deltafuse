"""The write leash: a diff's result against the write sets of its Changes (kernel, no LLM).

3.4 П2: the Core's records, the pin and the Core-owned files, the human's settings, the voucher for
bytes the Core wrote, the capability catalog, and the scope - every changed path in the standing write
set of a Change that acted in the diff (core/writeset.py), or allowed by the human. The phases at the
gates are writeset.py's; the hook's installation is hook.py's; a host's write envelope (`next --json`
`write`) is built here from a step and its Change's set.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any, Callable, Iterable

import yaml

from deltafuse.core.context import (
    DEFAULT_CHANGE_ROUTE,
    PHASE_CONTRACTS,
    load_change_route,
    matches_contract_globs,
    phase_allowed_paths,
    phase_write_globs,
    posix_relpath,
)
from deltafuse.core.config import config_section
from deltafuse.core import manifest as manifest_module
from deltafuse.core import receipts
from deltafuse.core import product_layout as product_layout_module
from deltafuse.core.product_layout import CHANGE_HOMES, normalize_line_endings, product_layout
from deltafuse.core.layout import product_path_error
from deltafuse.core.lock import normalize_leash_mode
from deltafuse.core.frontmatter import parse_frontmatter
from deltafuse.core.queue import WorkItem
from deltafuse.core.writeset import _segments_match

DEFAULT_LEASH_MODE = "enforce"
# `head` for "the index": the pre-commit hook judges the staged tree, which is what git commits
# (df-leash #1); the hook sets INDEX_ENV so `deltafuse leash` knows it runs there.
INDEX = ":index"
INDEX_ENV = "DELTAFUSE_LEASH_INDEX"


SPEC_WRITE_GLOBS = ("docs/spec/**",)
# DF3-007: the Core's records change only through the deltafuse CLI: a Change's journal, its
# manifests and declaring copies, and the product-level records in .deltafuse/receipts/ are judged
# by core_record_errors (3.4 П1); the shared 3.3 journals are gone (`init --force` moves them).
# gate-password.yaml: a Worker that replaced the hash with its own password, or
# deleted it, could answer the Human Gate itself.
# bench.yaml: the bench's seed-integrity trust root - score.py reads
# `seed_hashes` from it to judge `code.untouched`, so rewriting those digests
# erases the Worker's own premature src/ edits (bench mutant M08) and every check
# downstream still reads green. Written by the bench harness that initializes the
# product (deltafuse-bench's init_product), never by the Worker.
# The shared 3.3 journals: nothing reads or writes them; their names stay the Core's, and only
# `init --force` removes them (moved to docs/archive/legacy-3.3/, its record vouches for the removal).
LEGACY_CORE_FILES = frozenset({"transitions.jsonl", "gate-journal.jsonl", "journal-head"})
CORE_OWNED = LEGACY_CORE_FILES | {"gate-password.yaml", "bench.yaml"}
# Who legitimately writes a Core-owned file that is not a journal.
CORE_OWNED_WRITER = {"bench.yaml": "the bench harness that initialized this product"}


class LeashError(Exception):
    """Product root / git / queue error before a diff can be judged."""


def _unique(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        text = raw.replace("\\", "/").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def leash_mode_of(raw: Any) -> str:
    """The mode a `workflow.leash` value means. A missing key, or a value that is no mode, is
    `enforce` - for every reader (FW-6: the guard and the leash command read missing as `enforce`,
    `advance` and the installer as `off`, so a commit that deleted the key relaxed nothing in the
    guard's eyes and switched the check at `advance` off)."""
    return normalize_leash_mode(raw) or DEFAULT_LEASH_MODE


def load_leash_mode(product_root: Path) -> str:
    return leash_mode_of(config_section(product_root, "workflow").get("leash"))


CONFIG_REL = ".deltafuse/config.yaml"
_LEASH_STRENGTH = {"off": 0, "advisory": 1, "enforce": 2}


def config_at(product_root: Path, rev: str | None) -> dict[str, Any] | None:
    """`.deltafuse/config.yaml` as of a revision (INDEX: staged; None: the working tree).

    None when it is absent there or is not a YAML mapping."""
    data = _bytes_at(Path(product_root), CONFIG_REL, head=rev)
    if data is None:
        return None
    try:
        parsed = yaml.safe_load(data.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _guarded_workflow(data: dict[str, Any]) -> tuple[str, tuple[str, ...] | None]:
    """(leash mode, code roots) of a config mapping, normalized the way the Core reads them."""
    workflow = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
    mode = leash_mode_of(workflow.get("leash"))
    roots = workflow.get("code_roots")
    clean = (
        tuple(dict.fromkeys(posix_relpath(r.strip()) for r in roots if isinstance(r, str) and r.strip()))
        if isinstance(roots, list) else ()
    )
    return mode, clean or None


def verdict_leash_mode(product_root: Path, *, base: str | None, head: str | None) -> str:
    """The mode a diff is judged in: its base's, or a stricter one the judged tree or the working
    tree sets (df-leash #3: a tree that relaxes the mode is not judged in the mode it sets itself;
    the human who turns `enforce` on has it at once)."""
    modes: list[str] = []
    for rev in dict.fromkeys((base, head, None)):
        data = config_at(product_root, rev)
        if data is None:
            continue
        workflow = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
        modes.append(leash_mode_of(workflow.get("leash")))
    if not modes:
        return load_leash_mode(product_root)
    return max(modes, key=lambda mode: _LEASH_STRENGTH.get(mode, 0))


def config_guard_errors(product_root: Path, *, base: str, head: str | None) -> list[str]:
    """A judged tree that relaxes `workflow.leash` or changes `workflow.code_roots` (df-leash #3).

    The leash judges a tree with its base's mode and code roots; a change of them in the tree
    being judged is outside every Worker envelope (`.deltafuse/**` is exempt as a whole, so the
    mode and the roots were the one thing a commit could change to judge itself). A stricter
    mode is no violation: it is judged by the mode it replaces.
    """
    before = config_at(product_root, base)
    after = config_at(product_root, head)
    if before is None or after is None:
        return []
    if vouched_path(product_root, CONFIG_REL, head=head, vouched=vouched_digests(product_root, head=head, base=base)):
        # 3.4 П2: the human's allowance vouches for these bytes - or `init`'s record, over bytes it saw at the
        # base (3.4 П3: `workflow.tests` in place of the 3.3 `test_commands`; П11: not an edit made before it).
        return []
    (mode_before, roots_before), (mode_after, roots_after) = _guarded_workflow(before), _guarded_workflow(after)
    errors: list[str] = []
    if _LEASH_STRENGTH[mode_after] < _LEASH_STRENGTH[mode_before]:
        errors.append(
            f"leash: '{CONFIG_REL}' sets workflow.leash from '{mode_before}' to '{mode_after}'; the "
            f"leash is the human's setting, outside every Worker envelope, and this diff is judged "
            f"as '{mode_before}'"
        )
    if roots_after != roots_before:
        errors.append(
            f"leash: '{CONFIG_REL}' changes workflow.code_roots from {list(roots_before or ())} to "
            f"{list(roots_after or ())}; they decide what is product code, are the human's setting, "
            f"outside every Worker envelope, and this diff is judged with the old ones"
        )
    # Audit 3 (B-6): what the whole suite is, how long it may run and the task budget decide how
    # the Worker's evidence is judged, as the mode and the roots decide its envelope.
    for key, before_value, after_value in _human_setting_changes(before, after):
        errors.append(
            f"leash: '{CONFIG_REL}' changes {key} from {before_value!r} to {after_value!r}; it decides "
            "how the Worker's evidence is judged, is the human's setting, outside every Worker "
            "envelope, and evidence is judged with the committed value"
        )
    # 3.4 П11: the way out is the human's allowance of the file, the same as for any path in no write set.
    return [f"{error}; {allowance_hint(CONFIG_REL)}" for error in errors]


def _human_setting_changes(before: dict[str, Any], after: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """(key, before, after) for each human setting besides the leash mode and the code roots that
    differs between two config mappings (config.HUMAN_WORKFLOW_KEYS, config.HUMAN_TOP_KEYS)."""
    from deltafuse.core.config import HUMAN_TOP_KEYS, HUMAN_WORKFLOW_KEYS

    def workflow(data: dict[str, Any]) -> dict[str, Any]:
        return data.get("workflow") if isinstance(data.get("workflow"), dict) else {}

    out: list[tuple[str, Any, Any]] = []
    for key in HUMAN_WORKFLOW_KEYS:
        if key in {"leash", "code_roots"}:
            continue  # judged above, normalized
        if workflow(before).get(key) != workflow(after).get(key):
            out.append((f"workflow.{key}", workflow(before).get(key), workflow(after).get(key)))
    for key in HUMAN_TOP_KEYS:
        if before.get(key) != after.get(key):
            out.append((key, before.get(key), after.get(key)))
    return out


def load_baseline(product_root: Path) -> str:
    raw = str(config_section(product_root, "project").get("baseline") or "draft").strip().lower()
    return "accepted" if raw == "accepted" else "draft"


def _task_paths_in_set(product_root: Path, item: WorkItem) -> list[str]:
    """The task's `allowed_paths` that its Change's standing write set holds (3.4 П2): a path added to
    the task file after the `decomposed` record opens nothing."""
    from deltafuse.core.writeset import covers, standing_of

    if not item.task_path or not (product_root / item.task_path).is_file():
        return []
    try:
        meta, _ = parse_frontmatter((product_root / item.task_path).read_text(encoding="utf-8"))
    except Exception:
        return []
    allowed = [row for row in (meta.get("allowed_paths") or [])
               if isinstance(row, str) and product_path_error(row) is None]  # FW-8
    change = product_root / item.path if item.path else None
    if change is not None and (change / "change.yaml").is_file():
        ws = standing_of(change)
        if not ws.get("initial"):
            allowed = [row for row in allowed if row in (ws.get("paths") or []) or covers(ws, row, product_root=product_root)]
    return allowed


def _change_dir(product_root: Path, item: WorkItem) -> Path | None:
    if not item.path:
        return None
    path = product_root / item.path
    if path.is_dir():
        return path
    return None


_ANY_CHANGE = "docs/changes/*/"
_CHANGE_HOMES = CHANGE_HOMES


def _own_change(globs: list[str], item: WorkItem) -> list[str]:
    """The globs with `docs/changes/*/` narrowed to the item's own Change directory (FW-11).

    The phase contracts name "a Change" as `docs/changes/*/`; an envelope built from them covered
    the same file of every other Change, a converged one included."""
    home = posix_relpath(item.path).rstrip("/") if item.path else ""
    if not home.startswith(_CHANGE_HOMES):
        return globs
    return [home + "/" + glob[len(_ANY_CHANGE):] if glob.startswith(_ANY_CHANGE) else glob for glob in globs]


def envelope_write_globs(item: WorkItem, product_root: Path) -> list[str]:
    """What the item's step may write, with the Change's own files named in its own directory."""
    return _own_change(_envelope_write_globs(item, product_root), item)


def _envelope_write_globs(item: WorkItem, product_root: Path) -> list[str]:
    step = item.step or ""
    if item.allowed_write:
        writes = list(item.allowed_write)
    elif step in PHASE_CONTRACTS:
        writes = list(phase_write_globs(step, DEFAULT_CHANGE_ROUTE, product_root))
    else:
        writes = []
    change_dir = _change_dir(product_root, item)
    route = DEFAULT_CHANGE_ROUTE
    if change_dir is not None:
        route, _ = load_change_route(change_dir)
        route = route or DEFAULT_CHANGE_ROUTE
        if not item.allowed_write:
            writes = list(phase_write_globs(step, route, product_root))
    allowed_paths = _task_paths_in_set(product_root, item)
    if step in {"declare", "implement"} and allowed_paths:
        phase = phase_write_globs(step, route, product_root)
        # Declare writes tests plus the product stub its task declared: a
        # compiled language cannot compile a test against a symbol that does not
        # exist yet, so the throwing stub has to be on disk before Red can be
        # taken at all (declare/SKILL.md; test_reports.py reads a JVM `<error>`
        # as a test that ran and failed for exactly that reason). Only the
        # task's own product paths qualify, and never `docs/changes/**` - that is
        # where the declaration bounding them lives.
        # Which globs are the Change's own files and which are test roots is the layout's to
        # say (S2): the spelling `tests` was the test side, so under `svc/tests/**` Declare
        # could write no test its task had not listed.
        layout = product_layout(product_root)

        def change_glob(glob: str) -> bool:
            return glob.replace("\\", "/").startswith("docs/changes")

        def test_glob(glob: str) -> bool:
            return not change_glob(glob) and layout.is_test_root(glob)

        product_phase = list(phase)
        if step == "declare":
            product_phase = [
                glob
                for glob in phase_write_globs("implement", route, product_root)
                if not change_glob(glob) and not test_glob(glob)
            ]
        change_side = [glob for glob in phase if change_glob(glob)]
        test_side = [glob for glob in phase if test_glob(glob)]
        product_side = [path for path in allowed_paths if matches_contract_globs(path, product_phase)]
        return _unique(change_side + test_side + product_side)
    return _unique(writes)


def envelope_read_globs(item: WorkItem, product_root: Path | None = None) -> list[str]:
    if item.allowed_read:
        return _unique(list(item.allowed_read))
    if item.step:
        return _unique(phase_allowed_paths(item.step, "read", product_root))
    return []


def build_envelope(item: WorkItem | None, product_root: Path) -> dict[str, Any] | None:
    """Write envelope for a ready Worker step. None when the Worker must not write."""
    if item is None or item.kind != "ready" or not item.step:
        return None
    return {
        "step": item.step,
        "change": item.change_id,
        "task": item.task,
        "write": envelope_write_globs(item, product_root),
        "read": envelope_read_globs(item, product_root),
    }


def path_in_envelope(rel_path: str, write_globs: list[str]) -> bool:
    """A Change's own files are matched segment by segment: `*` stays inside one directory, `**`
    crosses them (FW-11: fnmatch's `*` crosses `/`, so `docs/changes/*/request.md` covered
    `docs/changes/CHG-702/deep/nested/request.md`). Product globs keep fnmatch, as tasks write them."""
    rel = posix_relpath(rel_path)
    for raw in write_globs:
        glob = raw.replace("\\", "/")
        if glob.startswith(_CHANGE_HOMES):
            if _segments_match(rel.split("/"), glob.split("/")):
                return True
        elif matches_contract_globs(rel, [glob]):
            return True
    return False


def envelope_errors(rel_paths: list[str], envelope: dict[str, Any] | None, *, baseline: str = "draft") -> list[str]:
    """The paths a host's write envelope (`write` of `next --json`) does not cover: what a host - or
    the bench - checks of one step's writes (deltafuse_bench.core_bridge reads it). The Core's own verdict is the
    write sets' (check_paths)."""
    globs = [g for g in (envelope or {}).get("write") or [] if isinstance(g, str)]
    step = (envelope or {}).get("step") or "no"
    out: list[str] = []
    for raw in _unique(rel_paths):
        rel = posix_relpath(raw)
        top, _, tail = rel.partition("/")
        if top == ".deltafuse" and tail in CORE_OWNED:
            out.append(f"leash: '{raw}' is Core-owned; mutate it only through "
                       f"{CORE_OWNED_WRITER.get(tail, 'the deltafuse CLI')} (DF3-007)")
            continue
        if is_exempt_path(rel) or (baseline != "accepted" and matches_contract_globs(rel, SPEC_WRITE_GLOBS)):
            continue
        if not path_in_envelope(rel, globs):
            out.append(f"leash: '{raw}' is outside the {step} write envelope")
    return out


def is_exempt_path(rel_path: str) -> bool:
    """A path the leash does not judge (R5): the layout's exempt list, nothing else."""
    return product_layout_module.is_exempt_path(rel_path)


def structural_kind(rel_path: str) -> str | None:
    """The Writer kind of a structural Change artifact, or None for prose and code.

    Roadmap item 1: these files are structure the Worker never writes by hand;
    `deltafuse artifact write` writes them and the Core rewrites their status.
    """
    from deltafuse.core.model import kind_of_product_path

    kind = kind_of_product_path(posix_relpath(rel_path))
    # change.yaml is written by `deltafuse new` and the Core as much as by the Writer: not structural here.
    return None if kind == "change" else kind


def _git(root: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=text, check=False)
    except OSError as ex:  # no git at all: answer as git would for a missing revision
        empty = "" if text else b""
        return subprocess.CompletedProcess(["git", *args], 127, empty, str(ex) if text else str(ex).encode())


def _git_bytes(product_root: Path, ref: str, rel_path: str) -> bytes | None:
    """File bytes at a revision (or the index, INDEX); None when the file (or the revision) is absent."""
    spec = f":{rel_path}" if ref == INDEX else f"{ref}:{rel_path}"
    # `cat-file`, not `show`: `git show <rev>:<path>` first tries the argument as a file name, and
    # on Windows without core.longpaths a long one dies with "Filename too long" - the file then
    # read as absent, and an archived Change's record as a deletion (re-probe 2026-11-17).
    proc = _git(product_root, "cat-file", "blob", spec, text=False)
    return proc.stdout if proc.returncode == 0 else None


def _bytes_at(product_root: Path, rel_path: str, *, head: str | None) -> bytes | None:
    if head:
        return _git_bytes(product_root, head, rel_path)
    path = product_root / rel_path
    return path.read_bytes() if path.is_file() else None


CATALOG_REL = "docs/spec/_capabilities.yaml"
LOCK_REL = ".deltafuse/lock.yaml"


def _vouched_bytes(data: bytes | None, digests: set[str]) -> bool:
    """Whether a known writer wrote *data*, its line endings aside.

    Audit 3 (B, `git stash -u` / `pop` under core.autocrlf=true): git gave the Writer's LF bytes
    back with CRLF, the digest no longer matched the receipt, and the leash called routing.yaml and
    a slice "written by hand". Every writer writes LF; a checkout's line endings are not an edit.
    """
    if data is None:
        return False
    return (hashlib.sha256(data).hexdigest() in digests
            or hashlib.sha256(normalize_line_endings(data)).hexdigest() in digests)


def base_holder(product_root: Path, base: str | None) -> Callable[[str, str], bool]:
    """Whether the base of a diff holds a path's bytes by their digest (`deleted`: holds no such file).
    No base: no file. What an `init` record saw (`act.was`) is asked this (3.4 П11)."""
    root = Path(product_root)

    def holds(rel: str, digest: str) -> bool:
        data = _git_bytes(root, base, rel) if base else None
        if digest == receipts.DELETED:
            return data is None
        return _vouched_bytes(data, {digest})

    return holds


def vouched_digests(
    product_root: Path, *, head: str | None = None, base: str | None = None
) -> dict[str, set[str]]:
    """sha256 of every write whose writer is known, per path: core/receipts.py's `vouched`, with an
    `init` record's paths judged by what the diff's ``base`` holds (3.4 П11; no base: no file there).

    The digests are not keyed: like the journals, this proves the shape of the Core's path, not
    provenance (docs/contracts/leash.md).
    """
    from deltafuse.core.receipts import vouched

    return vouched(product_root, head=head, base_holds=base_holder(product_root, base))


def _catalog_split(data: Any) -> tuple[dict[str, Any], Any]:
    """(`<domain>.<name>` -> entry, the catalog without its entries)."""
    import copy

    skeleton = copy.deepcopy(data) if isinstance(data, dict) else {}
    entries: dict[str, Any] = {}
    domains = skeleton.get("domains") if isinstance(skeleton.get("domains"), dict) else {}
    for domain, node in domains.items():
        if isinstance(node, dict) and isinstance(node.get("capabilities"), dict):
            for name, entry in node["capabilities"].items():
                entries[f"{domain}.{name}"] = entry
            node["capabilities"] = {}
    return entries, skeleton


def catalog_entries_vouched(
    product_root: Path, *, base: str | None, head: str | None, vouched: dict[str, set[str]]
) -> bool:
    """Every entry of the capability catalog that differs from the base is one a record vouches
    for by its own key (`capability propose`, the activation in `decide --spec`), and nothing else
    changed but a new domain node as `propose` adds it (3.4 П1, owner's decision 4)."""
    from deltafuse.core import receipts

    root = Path(product_root)
    after = _bytes_at(root, CATALOG_REL, head=head)
    if after is None:
        return False
    try:
        now = yaml.safe_load(after.decode("utf-8")) or {}
        then = yaml.safe_load((_bytes_at(root, CATALOG_REL, head=base or "HEAD") or b"").decode("utf-8")) or {}
    except (UnicodeDecodeError, yaml.YAMLError):
        return False
    entries_now, skeleton_now = _catalog_split(now)
    entries_then, skeleton_then = _catalog_split(then)
    if isinstance(skeleton_now, dict) and isinstance(skeleton_then, dict):
        added = (skeleton_now.get("domains") or {}).keys() - (skeleton_then.get("domains") or {}).keys()
        for domain in added:
            if skeleton_now["domains"][domain] == {"summary": domain, "capabilities": {}}:
                skeleton_then.setdefault("domains", {})[domain] = skeleton_now["domains"][domain]
    if skeleton_now != skeleton_then:
        return False
    for name in set(entries_now) | set(entries_then):
        if entries_now.get(name) == entries_then.get(name):
            continue
        digests = vouched.get(receipts.catalog_key(name), set())
        want = receipts.entry_digest(entries_now[name]) if name in entries_now else receipts.DELETED
        if want not in digests:
            return False
    return True


def hand_written_errors(
    product_root: Path, rel_path: str, *, head: str | None, vouched: dict[str, set[str]]
) -> list[str]:
    """A structural artifact whose bytes no known writer produced."""
    kind = structural_kind(rel_path)
    if kind is None:
        return []
    rel = posix_relpath(rel_path)
    data = _bytes_at(Path(product_root), rel, head=head)
    if data is None:
        return []  # deleted: the envelope decides
    if _vouched_bytes(data, vouched.get(rel, set())):
        return []
    return [
        f"leash: '{rel}' was written by hand; write {kind} artifacts with "
        f"`deltafuse artifact write --kind {kind} --change <change-dir>` (roadmap item 1)"
    ]


ARCHIVE_HOME = "docs/archive/changes"


def vouched_path(product_root: Path, raw: str, *, head: str | None, vouched: dict[str, set[str]]) -> bool:
    """A record of the Core vouches for this path as it is at ``head``: its bytes, or its removal."""
    rel = posix_relpath(raw)
    digests = vouched.get(rel)
    if not digests:
        return False
    data = _bytes_at(Path(product_root), rel, head=head)
    if data is None:
        return receipts.DELETED in digests
    return _vouched_bytes(data, digests - {receipts.DELETED})


def _base_journal_rows(product_root: Path, rel: str, *, base: str | None, head: str | None) -> list[dict[str, Any]]:
    """A Change journal's records at the base: at its own path, or - for a Change the judged diff
    archives - at the live directory its `archive` record names (`from`)."""
    root = Path(product_root)
    data = _bytes_at(root, rel, head=base or "HEAD")
    if data is None and rel.startswith(ARCHIVE_HOME + "/"):
        rows = _rows_of(_bytes_at(root, rel, head=head))
        source = _archived_from(rows, str(rows[0].get("change")) if rows else "")
        if source:
            data = _bytes_at(root, f"{source}/{receipts.JOURNAL}", head=base or "HEAD")
    return _rows_of(data)


def core_record_errors(
    product_root: Path,
    rel: str,
    *,
    base: str | None = None,
    head: str | None = None,
    moved: Callable[[str], bool] | None = None,
) -> list[str]:
    """Why a Change journal, manifest, declared-gate copy or product-level record in the diff is
    not what the Core writes (empty = valid). 3.4 П1: the journal at the base is a prefix of the
    journal now and its chain is intact; a manifest or a copy is named by its content; a
    product-level record is only ever added."""
    root = Path(product_root)
    kind = receipts.record_path_kind(rel)
    data = _bytes_at(root, rel, head=head)
    if kind == "product":
        before = _bytes_at(root, rel, head=base or "HEAD")
        if before is not None:
            if data is None:
                return ["a product-level record was removed; they are only ever added"]
            try:
                same = json.loads(before.decode("utf-8")) == json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                same = False
            return [] if same else ["a product-level record was changed; they are only ever added"]
        return receipts.product_record_errors(rel.rsplit("/", 1)[-1], data)
    if data is None:
        if moved is not None and moved(rel):
            return []  # moved with its Change to the archive
        return ["removed; the Core's records of a Change go to the archive with it, never away"]
    if kind == "journal":
        rows, problems = receipts.parse_journal(data.decode("utf-8", errors="replace"))
        meta = _bytes_at(root, rel.rsplit("/", 1)[0] + "/change.yaml", head=head)
        try:
            loaded = yaml.safe_load((meta or b"").decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError):
            loaded = None
        change_id = loaded.get("id") if isinstance(loaded, dict) and isinstance(loaded.get("id"), str) else None
        errors = receipts.chain_errors_of(rows, change_id=change_id, problems=problems)
        old = _base_journal_rows(root, rel, base=base, head=head)
        if [receipts.canonical(row) for row in rows[: len(old)]] != [receipts.canonical(row) for row in old]:
            errors.insert(0, "records at the base were edited, removed or reordered; a Change journal is append-only")
        return errors
    name = rel.rsplit("/", 1)[-1]
    if kind == "manifest":
        folder = rel.rsplit("/", 1)[0]

        def read(other: str) -> str | None:
            found = _bytes_at(root, f"{folder}/{other}", head=head)
            return None if found is None else found.decode("utf-8", errors="replace")

        return manifest_module.file_errors(name, read)
    if receipts.content_digest(data) != name:
        return [f"'{name}' is not the digest of its content: a declared-gate copy was edited"]
    return []


@dataclass(frozen=True)
class ActiveChange:
    """A Change that acted in the judged diff: its journal (or change.yaml) differs from the base.

    ``homes`` are its directory at the judged head and, for one archived in the diff, the live
    directory it left (the `archive` record's `from`); ``write_set`` is its standing set there."""

    change_id: str
    home: str
    homes: tuple[str, ...]
    write_set: dict[str, Any]


def _rows_of(data: bytes | None) -> list[dict[str, Any]]:
    return receipts.parse_journal((data or b"").decode("utf-8", errors="replace"))[0]


def _archived_from(rows: list[dict[str, Any]], change_id: str) -> str | None:
    """The live directory an archived Change left: its `archive` record's `from` (3.4 П2)."""
    for row in reversed(rows):
        if row.get("kind") == "archive":
            source = (row.get("act") or {}).get("from")
            return posix_relpath(source) if isinstance(source, str) and source else f"docs/changes/{change_id}"
    return None


def _change_homes_at(product_root: Path, head: str | None) -> list[str]:
    """Every Change directory (a folder with change.yaml) under docs/changes and docs/archive/changes at
    ``head`` (a revision, the index, or None for the working tree)."""
    root = Path(product_root)
    if head is None:
        names = [p.relative_to(root).as_posix() for home in CHANGE_HOMES for p in (root / home).glob("*/change.yaml")]
    else:
        listing = ("ls-files", "--") if head == INDEX else ("ls-tree", "-r", "--name-only", head, "--")
        try:
            names = _git_names(root, *listing, *(h.rstrip("/") for h in CHANGE_HOMES), what="list Changes")
        except LeashError:
            names = []
    out = []
    for name in names:
        parts = posix_relpath(name).split("/")
        if parts[-1] != "change.yaml":
            continue
        if (len(parts) == 4 and parts[:2] == ["docs", "changes"]) or (
            len(parts) == 5 and parts[:3] == ["docs", "archive", "changes"]
        ):
            out.append("/".join(parts[:-1]))
    return sorted(set(out))


def active_changes(
    product_root: Path, *, base: str | None, head: str | None, dirty: Iterable[str], acting: Iterable[str] = ()
) -> list[ActiveChange]:
    """The Changes that acted in the diff (owner's decision 2): a file of their directory is among the
    changed paths ``dirty`` - their journal grew, they are new, or they moved to the archive (the live
    directory they left is theirs too). A Change idle in the range covers nothing, or every archived
    Change would open its paths for good. ``acting`` names Change directories that act now whatever the
    diff says (the one whose gate `done` is recording)."""
    from deltafuse.core.gates import fold_rows
    from deltafuse.core.writeset import standing

    root = Path(product_root)
    acting = {posix_relpath(a) for a in acting}
    changed = [posix_relpath(p) for p in dirty]
    out: list[ActiveChange] = []
    for home in _change_homes_at(root, head):
        now = _bytes_at(root, f"{home}/{receipts.JOURNAL}", head=head)
        try:
            meta = yaml.safe_load((_bytes_at(root, f"{home}/change.yaml", head=head) or b"").decode("utf-8"))
        except (UnicodeDecodeError, yaml.YAMLError):
            meta = None
        change_id = str(meta.get("id")) if isinstance(meta, dict) and meta.get("id") else home.rsplit("/", 1)[-1]
        rows = _rows_of(now)
        homes = [home]
        source = _archived_from(rows, change_id) if home.startswith(ARCHIVE_HOME + "/") else None
        if source:
            homes.append(source)
        if home not in acting and not any(p.startswith(h + "/") for h in homes for p in changed):
            continue
        out.append(ActiveChange(change_id, home, tuple(homes), standing(fold_rows(rows, change_id).held)))
    return out


def _moved_with(active: list[ActiveChange], product_root: Path, head: str | None) -> Callable[[str], bool]:
    """Whether a Core record missing from a live Change directory went to the archive with its Change."""

    def judge(rel: str) -> bool:
        parts = posix_relpath(rel).split("/")
        if len(parts) < 4 or parts[:2] != ["docs", "changes"]:
            return False
        live, tail = "/".join(parts[:3]), "/".join(parts[3:])
        for change in active:
            if live in change.homes[1:] and _bytes_at(Path(product_root), f"{change.home}/{tail}", head=head) is not None:
                return True
        return False

    return judge


def _in_a_set(rel: str, active: list[ActiveChange], product_root: Path) -> ActiveChange | None:
    from deltafuse.core.writeset import covers

    for change in active:
        if covers(change.write_set, rel, product_root=product_root, homes=change.homes):
            return change
    return None


def _idle_owner(rel: str, product_root: Path, active: list[ActiveChange]) -> str | None:
    """A live Change of the working tree whose set holds the path but which did not act in the diff."""
    from deltafuse.core.writeset import covers, standing_of

    acted = {change.home for change in active}
    for home in _change_homes_at(Path(product_root), None):
        if home in acted or not home.startswith("docs/changes/"):
            continue
        if covers(standing_of(Path(product_root) / home), rel, product_root=product_root, homes=[home]):
            return home
    return None


def allowance_hint(rel: str) -> str:
    return (f"restore it, or ask the human: `deltafuse decide <product-root> --allow {rel} --note \"<why>\"` "
            "(the human commits the allowance with it)")


def check_paths(
    rel_paths: list[str],
    *,
    product_root: Path,
    base: str | None,
    head: str | None,
    baseline: str = "draft",
    active: list[ActiveChange] | None = None,
) -> list[str]:
    """Violations of the diff from ``base`` to ``head`` against the write sets (3.4 П2, section 4.1).

    In order, for each path: the Core's records (`core_record_errors`); removing the pin; the Core-owned
    files; the exempt paths (R5) and the specification while `project.baseline: draft`; bytes (or a
    removal) a record of the Core vouches for - the Writer, `decide`, the human's allowance, `init` -
    with a structural artifact still asked whether its bytes are the Writer's; the capability catalog by
    its records; a path in the standing write set of a Change that acted in the diff. Anything else is a
    violation: no queue, no chain of steps, no dating, no commit judged on its own - only the result.
    """
    root = Path(product_root)
    if active is None:
        active = active_changes(root, base=base, head=head, dirty=rel_paths)
    errors: list[str] = []
    vouched = vouched_digests(root, head=head, base=base)
    moved = _moved_with(active, root, head)
    for raw in _unique(rel_paths):
        rel = posix_relpath(raw)
        top, _, tail = rel.partition("/")
        if receipts.record_path_kind(rel) is not None:
            # 3.4 П1: a Change journal, a manifest, a declared-gate copy, a product-level record.
            reasons = core_record_errors(root, rel, base=base, head=head, moved=moved)
            errors.extend(f"leash: '{raw}' is not what the Core writes: {reason} (DF3-007)" for reason in reasons)
            continue
        if top == ".deltafuse" and tail == "lock.yaml" and _bytes_at(root, LOCK_REL, head=head) is None:
            # df-leash #6: the pin tells the hook a branch has DeltaFuse at all.
            errors.append(
                f"leash: '{raw}' is removed; it pins DeltaFuse on this branch and only the human "
                "removes DeltaFuse (in a commit of their own, `git commit --no-verify`)"
            )
            continue
        if top == ".deltafuse" and tail in CORE_OWNED:
            if tail in LEGACY_CORE_FILES and vouched_path(root, raw, head=head, vouched=vouched):
                continue  # `init --force` moved it to docs/archive/legacy-3.3/, as its record says
            errors.append(
                f"leash: '{raw}' is Core-owned; mutate it only through "
                f"{CORE_OWNED_WRITER.get(tail, 'the deltafuse CLI')} (DF3-007)"
            )
            continue
        if rel.startswith(ARCHIVE_HOME + "/") and len(rel.split("/")) > 4:
            # FW-11 (3.4 П9: a converged Change goes to the archive at once): an archived Change is closed.
            home = "/".join(rel.split("/")[:4])
            if base is not None and _bytes_at(root, f"{home}/change.yaml", head=base) is not None:
                errors.append(f"leash: '{raw}' belongs to the archived Change {home}; an archived Change is "
                              "closed and its files are not written (FW-11)")
                continue
        if rel.startswith(".git/") or is_exempt_path(rel):
            continue
        if baseline != "accepted" and matches_contract_globs(rel, SPEC_WRITE_GLOBS):
            continue  # `project.baseline: draft`: Bootstrap writes the specification freely
        if vouched_path(root, raw, head=head, vouched=vouched):
            continue  # bytes a record vouches for: the Writer, `decide`, an allowance, `init`
        if rel == CATALOG_REL and catalog_entries_vouched(root, base=base, head=head, vouched=vouched):
            continue  # each changed entry is a record's (`capability propose`, the activation)
        found = _in_a_set(rel, active, root)
        if found is not None:
            errors.extend(hand_written_errors(root, raw, head=head, vouched=vouched))
            continue
        if structural_kind(rel) == "decision" and _bytes_at(root, rel, head=head) is not None:
            hand = hand_written_errors(root, raw, head=head, vouched=vouched)
            if hand:
                errors.extend(hand)  # FW-20: a Decision is the Writer's
                continue
        idle = _idle_owner(rel, root, active)
        if idle is not None:
            errors.append(
                f"leash: '{raw}' is in the write set of {idle}, but nothing of that Change is in this diff; "
                "commit the Change's directory together with its code"
                + ("" if head == INDEX or (head is not None) else
                   " (or judge the Change itself: `deltafuse leash <change-dir>`, which `done` does at a gate)")
            )
            continue
        errors.append(f"leash: '{raw}' is in the write set of no Change of this diff; {allowance_hint(raw)}")
    return errors


def main_branch(product_root: Path) -> str | None:
    """The branch a Change branches from (owner's decision 1): `workflow.base_branch`, else what
    `origin/HEAD` names, else `main` or `master` - whichever exists; None when none is known."""
    root = Path(product_root)
    data = config_at(root, "HEAD") or config_at(root, None) or {}
    workflow = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
    candidates: list[str] = []
    if isinstance(workflow.get("base_branch"), str) and workflow["base_branch"].strip():
        candidates.append(workflow["base_branch"].strip())
    origin = _git(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    if origin.returncode == 0 and (origin.stdout or "").strip():
        candidates.append((origin.stdout or "").strip())
    candidates += ["refs/heads/main", "refs/heads/master"]
    for ref in candidates:
        if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return None


def _merge_heads(root: Path) -> list[str]:
    path = _git(root, "rev-parse", "--git-path", "MERGE_HEAD")
    name = (path.stdout or "").strip()
    target = Path(name) if Path(name).is_absolute() else root / name
    if path.returncode != 0 or not target.is_file():
        return []
    return [line.strip() for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]


def installed_since(product_root: Path, base: str, tip: str = "HEAD") -> str | None:
    """The commit that installed DeltaFuse on ``tip``'s line since ``base``, or None.

    3.4.1 (D1): a product adopts DeltaFuse on a branch while its main branch has none, so the
    merge-base the leash judges from has no pin and every commit on that branch read as the one that
    installs DeltaFuse - under `enforce` nothing was judged. The first commit on the first-parent line
    from ``base`` to ``tip`` that carries the pin is that branch's install: what came after it is
    judged from it. None when ``base`` carries the pin itself, or when no commit up to ``tip`` does:
    then the judged tree (the index, the working tree, ``tip``) is the one that installs it."""
    root = Path(product_root)
    if _bytes_at(root, LOCK_REL, head=base) is not None:
        return None
    listing = _git(root, "rev-list", "--first-parent", "--reverse", f"{base}..{tip}")
    commits = (listing.stdout or "").split() if listing.returncode == 0 else []
    if not commits:
        return None
    # One `cat-file` for the whole line: a long adoption branch is one process, not one per commit.
    # Bytes, not text: a text-mode pipe on Windows would end each line with CRLF.
    probe = "".join(f"{commit}:{LOCK_REL}\n" for commit in commits).encode("utf-8")
    try:
        proc = subprocess.run(["git", "cat-file", "--batch-check"], cwd=root, input=probe, capture_output=True,
                              check=False)
    except OSError:
        return None
    answers = proc.stdout.decode("utf-8", errors="replace").splitlines() if proc.returncode == 0 else []
    for commit, answer in zip(commits, answers):
        if not answer.endswith(" missing") and " blob " in answer:
            return commit
    return None


def _install_note(where: str, base: str, installed: str) -> str:
    return (f"{where} has no DeltaFuse at {base[:12]}: judged from {installed[:12]}, the commit that "
            "installed it on this branch")


def judged_base(product_root: Path) -> tuple[str, str | None]:
    """(the commit the hook, `done` and `deltafuse leash <root>` judge from, a note or None).

    The merge-base of the main branch with HEAD, so a commit outside every set and its exact revert
    leave nothing to judge (A-6), and a merge of the main branch into a Change's branch brings in no
    one else's change. During a merge (`MERGE_HEAD`), the newest of the merge-bases with HEAD and with
    each head being merged. On the main branch itself that is HEAD: the uncommitted is judged.

    When that commit has no DeltaFuse - the branch adopts it while the main branch has none (D1) -
    the commit that installed it on HEAD's line (`installed_since`): the merge-base would make every
    commit of the branch the install, judged by nothing."""
    base, note = _main_merge_base(Path(product_root))
    installed = installed_since(Path(product_root), base)
    if installed is None:
        return base, note
    return installed, _install_note("the main branch", base, installed)


def _main_merge_base(root: Path) -> tuple[str, str | None]:
    branch = main_branch(root)
    if branch is None:
        return "HEAD", ("no main branch is known (workflow.base_branch, origin/HEAD, main or master): "
                        "the diff since this branch's HEAD is judged")
    bases: list[str] = []
    for tip in ["HEAD", *_merge_heads(root)]:
        proc = _git(root, "merge-base", branch, tip)
        found = (proc.stdout or "").strip()
        if proc.returncode == 0 and found and found not in bases:
            bases.append(found)
    if not bases:
        return "HEAD", f"HEAD shares no history with {branch}: the diff since HEAD is judged"
    for candidate in bases:
        if all(other == candidate or _git(root, "merge-base", "--is-ancestor", other, candidate).returncode == 0
               for other in bases):
            return candidate, None
    stamps = {b: int((_git(root, "show", "-s", "--format=%ct", b).stdout or "0").strip() or 0) for b in bases}
    return max(bases, key=lambda b: stamps[b]), None


def ignored_product_files(product_root: Path) -> list[str]:
    """Untracked files git ignores that lie in the product's code roots (FW-18).

    The leash listed untracked files with `--exclude-standard`, so `src/hidden.py` named by a
    `.gitignore` line was invisible to the leash, to `advance` and to CI. A directory git ignores
    as a whole (`target/`, `node_modules/`, an ignored `__pycache__/`) is build output and is not
    listed: that is thousands of files the human told git to leave alone, and `.gitignore` itself
    is judged.
    """
    root = Path(product_root)
    layout = product_layout(root)
    listing = ["ls-files", "--others", "--ignored", "--exclude-standard"]
    out: list[str] = []
    for name in _git_names(root, *listing, "--directory", what="list ignored files"):
        if not name.endswith("/"):
            out.append(name)
            continue
        folder = name.rstrip("/")
        if _git(root, "check-ignore", "-q", "--", folder).returncode == 0:
            continue  # the directory itself is ignored
        # Named as one entry only because every file in it is ignored, each by its own rule.
        out += _git_names(root, *listing, "--", folder, what="list ignored files")
    return [name for name in _unique(out) if layout.is_guarded(name)]


def git_dirty_paths(
    product_root: Path,
    *,
    base: str | None = None,
    head: str | None = None,
    ignored: bool = False,
) -> list[str]:
    """Changed paths as repo-relative posix names: what changed from ``base`` (a commit; HEAD when
    None) to ``head``.

    - ``head`` a revision (CI): the committed range, nothing of the working tree (a clean checkout has
      none, and in a working clone its untracked files are not part of the range - finding s1 of П2);
    - ``head=INDEX`` (the pre-commit hook): the staged tree, which is what the commit records;
    - ``head`` None: the working tree, its untracked files and - with ``ignored`` (the leash; not the
      evidence record of what a step changed) - the untracked files git ignores inside the code roots.

    """
    root = product_root.resolve()
    probe = _git(root, "rev-parse", "--show-toplevel")
    if probe.returncode != 0:
        err = (probe.stderr or probe.stdout or "git rev-parse failed").strip()
        raise LeashError(f"leash needs a git repository: {err}")
    if _git(root, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        raise LeashError(
            "leash needs one commit to diff against and this repository has no commit yet, "
            "so there is no baseline a write set can be judged against. Make an initial "
            "commit of the installed scaffold (`git add -A` then `git commit`), then run "
            "`deltafuse leash` again"
        )
    # --no-renames (df-leash #5): with rename detection a `git mv src/app.py docs/intake/app.py`
    # lists only the new path, and the product file's removal is never judged.
    diff_args = ["diff", "--name-only", "--no-renames"]
    if head == INDEX:
        diff_args += ["--cached", base or "HEAD"]
    elif head:
        # Three dots (df-leash #15): what `head` changed since it left `base`'s line.
        diff_args.append(f"{base or 'HEAD'}...{head}")
    else:
        diff_args.append(base or "HEAD")
    tracked = _git_names(root, *diff_args, what="read git diff")
    if head:
        return _unique(tracked)
    untracked = _git_names(root, "ls-files", "--others", "--exclude-standard", what="list untracked files")
    hidden = ignored_product_files(root) if ignored else []
    return _unique(tracked + untracked + hidden)


def merge_base(product_root: Path, base: str, head: str | None) -> str:
    """The commit `head` left `base`'s line at: what a `base...head` diff is taken from, and so
    the base a journal or a record is compared with (df-leash #15)."""
    proc = _git(Path(product_root), "merge-base", base, head or "HEAD")
    found = (proc.stdout or "").strip()
    if proc.returncode != 0 or not found:
        err = (proc.stderr or proc.stdout or "git merge-base failed").strip()
        raise LeashError(f"leash could not find where {head or 'HEAD'} left {base}: {err}")
    return found


def _git_names(root: Path, *args: str, what: str) -> list[str]:
    """Path names a git listing command prints, NUL-separated and unquoted.

    Audit 2026-11-16 (df-leash #4): under `core.quotePath` (git's default) a name with a byte
    above 0x7f comes out quoted and octal-escaped ("src/\\320\\274...py"), matched no glob, and a
    Cyrillic file in src/ was never judged. `-z` prints names raw; git writes them in UTF-8.
    """
    proc = subprocess.run(
        # `-z` right after the subcommand: after a `--` it would be read as a path.
        ["git", "-c", "core.quotePath=false", args[0], "-z", *args[1:]], cwd=root, capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace").strip()
        raise LeashError(f"leash could not {what}: {err or 'git failed'}")
    return [name for name in proc.stdout.decode("utf-8", errors="surrogateescape").split("\0") if name]


SUBDIRECTORY = (
    "{root} is a subdirectory of the git repository at {top}. DeltaFuse supports a product only at "
    "the root of its repository (or with no git): the pre-commit hook and the leash read paths "
    "from the repository root, so nothing in a subdirectory would be judged. Give the product its "
    "own repository (a submodule works); a monorepo layout is a roadmap item"
)


def repository_layout_error(product_root: Path | str) -> str | None:
    """Why git cannot judge this product, or None (FW-2, owner's decision R4).

    A product one level below its repository root was installed without a word: the hook was not
    installed (`.git` is not there), and the leash compared repository-relative names
    (`svc/src/app.py`) with product-relative globs (`src/**`), so no edit was ever judged."""
    root = Path(product_root).resolve()
    probe = root
    while not probe.is_dir() and probe != probe.parent:
        probe = probe.parent
    prefix = _git(probe, "rev-parse", "--show-prefix")
    if prefix.returncode != 0:
        return None  # no git, or not in a work tree
    if not (prefix.stdout or "").strip() and probe == root:
        return None  # the repository root itself
    top = _git(probe, "rev-parse", "--show-toplevel")
    return SUBDIRECTORY.format(root=root, top=(top.stdout or "").strip() or "above it")


def has_commit(product_root: Path) -> bool:
    return _git(Path(product_root), "rev-parse", "--verify", "--quiet", "HEAD").returncode == 0
