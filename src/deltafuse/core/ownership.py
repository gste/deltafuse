"""Code ownership: which capabilities a Change's code touched, and whether routing named them.

q4 decision D (backlog/roadmap/q4-analyze-routing/1-DECISION.md). `routing.yaml`
is written by the Worker and every later gate checks relative to it, so a
domain routing never claimed was invisible. The catalog already declares who
owns which code (`code_roots` per capability); this module reads that map and
the Change's code since its `intake` record (the manifests) and names the capabilities the
code entered without routing naming them. Deterministic: the records and the catalog, no git.

A path is `covered` when one of its owners is routed (primary or related),
`unrouted` when it has owners and none is routed - the defect - and `unowned`
when no capability claims it (a catalog gap, recorded, never judged).
`resolution` says how blind the check is: the share of covered paths with more
than one owner (1.0 when every capability shares one root).
"""

from __future__ import annotations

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


def change_code_paths(product_root: Path, change_path: Path) -> list[str] | None:
    """The product code the Change changed since its `intake` record, by the manifests (3.4 П2): the
    `code` section of that record against the disk now, without the test side. None before Intake."""
    from deltafuse.core import manifest
    from deltafuse.core.gates import fold

    record = fold(change_path).held.get("intake")
    digest = ((record or {}).get("tree") or {}).get("code")
    before = manifest.load(change_path, digest) if digest else None
    if before is None:
        return None
    now = manifest.compute(product_root, change_path, ("code",))["code"]
    layout = product_layout(product_root)
    return sorted(p for p in manifest.diff(before, now) if not layout.is_test(p))


def under_routing(product_root: Path | str, change_path: Path | str) -> dict[str, Any]:
    """The ownership record of a Change: what its code entered and what routing named."""
    root = Path(product_root)
    roots = capability_code_roots(root)
    paths = change_code_paths(root, Path(change_path))
    record: dict[str, Any] = {"unrouted": {}, "unowned": [], "resolution": None, "measurable": False}
    if not roots or paths is None or not paths:
        record["reason"] = (
            "catalog declares no code_roots" if not roots
            else "no intake record" if paths is None
            else "no code paths touched"
        )
        return record
    from deltafuse.core.writeset import standing_of

    routed = routed_capabilities(change_path)
    declared = [p for p in standing_of(change_path).get("paths") or [] if isinstance(p, str)]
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
