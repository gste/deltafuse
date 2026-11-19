"""Code ownership: which capabilities a Change's code touched, and whether routing named them.

q4 decision D (backlog/roadmap/q4-analyze-routing/1-DECISION.md). `routing.yaml`
is written by the Worker and every later gate checks relative to it, so a
domain routing never claimed was invisible. The catalog already declares who
owns which code (`code_roots` per capability); this module reads that map and
the Change's diff and names the capabilities the code entered without routing
naming them. Deterministic: git and the catalog, nothing else.

A path is `covered` when one of its owners is routed (primary or related),
`unrouted` when it has owners and none is routed - the defect - and `unowned`
when no capability claims it (a catalog gap, recorded, never judged).
`resolution` says how blind the check is: the share of covered paths with more
than one owner (1.0 when every capability shares one root).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.context import path_is_listed, posix_relpath
from deltafuse.core.product_layout import product_layout


DIRECT_SUFFIX = "/*"


def is_direct_root(root: str) -> bool:
    """`dir/*`: the files lying directly in `dir`, not the tree below it."""
    return root.endswith(DIRECT_SUFFIX)


def _root_prefix(raw: str) -> str:
    """`src/ratelimit`, `src/ratelimit/`, `src/ratelimit/**` -> `src/ratelimit/`.

    `src/ratelimit/*` stays as it is: a direct root (q6), which owns the files in
    that one directory and nothing below it. Fuse-Back splits a directory whose
    subdirectories belong to another capability; its own files need an owner too.
    """
    text = posix_relpath(str(raw)).rstrip("/")
    if text.endswith("/**"):
        text = text[:-3]
    elif text.endswith("**"):
        text = text[:-2].rstrip("/")
    elif text.endswith(DIRECT_SUFFIX):
        head = text[: -len(DIRECT_SUFFIX)].rstrip("/")
        return head + DIRECT_SUFFIX if head else ""
    return text.rstrip("/") + "/" if text else ""


def root_owns(root: str, rel: str) -> bool:
    """Whether a normalised root (`_root_prefix`) owns the repository-relative path."""
    if is_direct_root(root):
        head = root[: -len(DIRECT_SUFFIX)] + "/"
        return rel.startswith(head) and "/" not in rel[len(head):]
    return rel.startswith(root)


def roots_overlap(a: str, b: str) -> bool:
    """Whether two normalised roots can own the same path.

    A tree root `P/` contains everything under it; a direct root `D/*` holds only
    what lies in `D`. Two direct roots meet only on the same directory, and a
    direct root meets a tree root when the tree is `D` itself or one of its
    ancestors.
    """
    direct_a, direct_b = is_direct_root(a), is_direct_root(b)
    if direct_a and direct_b:
        return a == b
    if direct_a or direct_b:
        direct, tree = (a, b) if direct_a else (b, a)
        return (direct[: -len(DIRECT_SUFFIX)] + "/").startswith(tree)
    return a.startswith(b) or b.startswith(a)


def capability_code_roots(product_root: Path | str) -> dict[str, list[str]]:
    """capability -> path prefixes from `docs/spec/_capabilities.yaml`."""
    from deltafuse.core.integrity import load_capability_catalog

    catalog, errors = load_capability_catalog(Path(product_root))
    if errors or not isinstance(catalog, dict):
        return {}
    out: dict[str, list[str]] = {}
    for domain, body in (catalog.get("domains") or {}).items():
        caps = body.get("capabilities") if isinstance(body, dict) else None
        for name, cap in (caps or {}).items():
            roots = cap.get("code_roots") if isinstance(cap, dict) else None
            prefixes = [_root_prefix(r) for r in roots or [] if isinstance(r, str) and r.strip()]
            if prefixes:
                out[f"{domain}.{name}"] = [p for p in prefixes if p]
    return out


def owners(path: str, roots: dict[str, list[str]]) -> frozenset[str]:
    rel = posix_relpath(path)
    return frozenset(cap for cap, prefixes in roots.items() if any(root_owns(p, rel) for p in prefixes))


def routed_capabilities(change_path: Path | str) -> set[str]:
    """Primary and related capabilities over all claims of `routing.yaml`."""
    try:
        data = yaml.safe_load((Path(change_path) / "routing.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return set()
    out: set[str] = set()
    for row in (data.get("claims") or {}).values() if isinstance(data, dict) else ():
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("primary_capability"), str):
            out.add(row["primary_capability"])
        out.update(c for c in row.get("related_capabilities") or [] if isinstance(c, str))
    return out


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False)


def change_code_paths(product_root: Path, change_path: Path) -> list[str] | None:
    """Code paths the Change touched, or None without git history to tell.

    The base is the first commit that holds the Change's `change.yaml`: code
    changed after the Change existed is the Change's. Before that commit
    exists, the diff since HEAD is.
    """
    root = Path(product_root)
    if _git(root, "rev-parse", "--git-dir").returncode != 0:
        return None
    rel = Path(change_path).resolve().relative_to(root.resolve()).as_posix() + "/change.yaml"
    log = _git(root, "log", "--format=%H", "--diff-filter=A", "--", rel)
    commits = [line for line in (log.stdout or "").splitlines() if line.strip()]
    base = commits[-1] if commits else "HEAD"
    diff = _git(root, "diff", "--name-only", base)
    if diff.returncode != 0:
        return None
    untracked = _git(root, "ls-files", "--others", "--exclude-standard")
    paths = set((diff.stdout or "").splitlines()) | set((untracked.stdout or "").splitlines())
    # Not the code roots: a service repository keeps code in
    # `document-service/...` (bench case J03), outside `src/**`.
    # What is not product content at all - caches, build output, a stray `*.pyc` - is the layout's
    # to say (audit 2026-11-17, S2): the leash judges those since R5, so its exemptions no longer
    # keep them out of this record.
    layout = product_layout(root)
    return sorted(
        p for p in (posix_relpath(x) for x in paths if x.strip())
        if not layout.is_exempt(p)
        and not layout.is_excluded(p)
        and not p.startswith(("tests/", "docs/", "."))
    )


def _declared_paths(change_path: Path) -> list[str]:
    """The allowed_paths of the Change's tasks that are not cancelled."""
    from deltafuse.core.frontmatter import iter_frontmatter
    from deltafuse.core.gates import closed_tasks

    cancelled = {tid for tid, why in closed_tasks(change_path).items() if why == "cancelled"}
    out: list[str] = []
    for _, meta in iter_frontmatter(change_path / "tasks"):
        if meta.get("id") in cancelled or not isinstance(meta.get("allowed_paths"), list):
            continue
        out.extend(p for p in meta["allowed_paths"] if isinstance(p, str))
    return out


def under_routing(product_root: Path | str, change_path: Path | str) -> dict[str, Any]:
    """The ownership record of a Change: what its code entered and what routing named."""
    root = Path(product_root)
    roots = capability_code_roots(root)
    paths = change_code_paths(root, Path(change_path))
    record: dict[str, Any] = {"unrouted": {}, "unowned": [], "resolution": None, "measurable": False}
    if not roots or paths is None or not paths:
        record["reason"] = (
            "catalog declares no code_roots" if not roots
            else "no git history" if paths is None
            else "no code paths touched"
        )
        return record
    routed = routed_capabilities(change_path)
    declared = _declared_paths(Path(change_path))
    covered_owner_counts: list[int] = []
    for path in paths:
        found = owners(path, roots)
        if not found and declared and path_is_listed(path, declared):
            # O7: a root file a live task of this Change declares (`pom.xml`) is that task's, not
            # a catalog gap.
            record.setdefault("declared", []).append(path)
        elif not found:
            record["unowned"].append(path)
        elif found & routed:
            covered_owner_counts.append(len(found))
        else:
            for cap in sorted(found):
                record["unrouted"].setdefault(cap, []).append(path)
    record["measurable"] = True
    if covered_owner_counts:
        shared = sum(1 for n in covered_owner_counts if n > 1)
        record["resolution"] = round(shared / len(covered_owner_counts), 4)
    return record
