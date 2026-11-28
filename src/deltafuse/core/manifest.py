"""The manifest: `{path: sha256}` of the product's code, its specification and a Change (3.4, П1).

The Core takes it at every gate (every `advance`, a `decide` that moves the Change, `archive`) and
at every evidence run, and puts the digest of each section into the record (`tree`). What changed
between two moments is the difference of two manifests - computed by the Core from the disk,
without git and without commits (3.4-leash.md, decision 2).

Sections:

* `code` - the code roots (`workflow.code_roots`, core/product_layout.py) without caches and build
  output, the ops roots (`deploy/**`, `docs/ops/**`, `ops/**`), and - in a Change's manifest - the
  files its write set names outside the code roots (`pom.xml`; 3.4 П2);
* `spec` - `docs/spec/**`;
* `change` - the Change directory without its journal, manifests and snapshots.

Content is hashed line-ending-normalised (CRLF -> LF unless the file has a NUL), paths are POSIX
from the product root with their case kept; a deleted file is simply absent.

Stored by content in the Change directory: `manifests/<hex>.sha256`, where `<hex>` is the digest of
the full manifest - `<sha256>  <path>` lines sorted by path, LF, the sha256sum format. The first
manifest of a section in a Change is written in full; the next ones as a difference to the one
before (`base <hex>`, then `+<sha256>  <path>` and `-<path>`). The digest is always that of the
full manifest, so the same tree has the same digest in any Change and branch; a reader rebuilds it
along the `base` chain and checks it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable, Iterable

from deltafuse.core.product_layout import (
    BOOKKEEPING_PREFIXES,
    OPS_ROOTS,
    content_sha256,
    posix_relpath,
    product_layout,
)
from deltafuse.core.receipts import JOURNAL, MANIFESTS, SNAPSHOTS

SECTIONS = ("code", "spec", "change")
EVIDENCE_SECTIONS = ("code", "spec")
SUFFIX = ".sha256"
_MAX_DEPTH = 256


def _rel_dir(product_root: Path, change_dir: Path) -> str:
    return Path(change_dir).resolve().relative_to(Path(product_root).resolve()).as_posix()


def _extra_code(product_root: Path, change_dir: Path | str | None, write_set: dict | None) -> list[str]:
    """The files a Change's write set names outside the code roots (its standing set, or ``write_set``)."""
    from deltafuse.core import writeset

    if write_set is not None:
        return writeset.outside_code_roots(product_root, write_set)
    return writeset.outside_code_roots_of(product_root, change_dir)


def section_files(
    product_root: Path | str, section: str, change_dir: Path | str | None = None, *, write_set: dict | None = None
) -> list[str]:
    """The files of one section, product-relative POSIX paths, sorted."""
    root = Path(product_root)
    layout = product_layout(root)
    if section == "code":
        found = set(layout.code_files())
        for glob in OPS_ROOTS:
            found.update(rel for rel in layout.glob(glob) if not rel.startswith(BOOKKEEPING_PREFIXES))
        found.update(_extra_code(root, change_dir, write_set))
        return sorted(found)
    if section == "spec":
        return layout.spec_files()
    if section == "change":
        if change_dir is None or not Path(change_dir).is_dir():
            return []
        rel_dir = _rel_dir(root, Path(change_dir))
        out = []
        for rel in layout.walk(rel_dir):
            tail = rel[len(rel_dir) + 1:]
            if tail == JOURNAL or tail.startswith((MANIFESTS + "/", SNAPSHOTS + "/")):
                continue
            out.append(rel)
        return sorted(out)
    raise ValueError(f"unknown manifest section {section!r}")


def compute(
    product_root: Path | str, change_dir: Path | str | None = None, sections: Iterable[str] = SECTIONS,
    *, write_set: dict | None = None,
) -> dict[str, dict[str, str]]:
    """Section -> {path: sha256}, as the disk is now."""
    root = Path(product_root)
    out: dict[str, dict[str, str]] = {}
    for section in sections:
        entries: dict[str, str] = {}
        for rel in section_files(root, section, change_dir, write_set=write_set):
            try:
                entries[rel] = content_sha256(root / rel)
            except OSError:
                continue
        out[section] = entries
    return out


def render(entries: dict[str, str]) -> str:
    """The full manifest: `<sha256>  <path>` per line, sorted by path, LF."""
    return "".join(f"{entries[path]}  {path}\n" for path in sorted(entries))


def digest(entries: dict[str, str]) -> str:
    return hashlib.sha256(render(entries).encode("utf-8")).hexdigest()


def diff(a: dict[str, str], b: dict[str, str]) -> dict[str, tuple[str | None, str | None]]:
    """Path -> (digest in a, digest in b) for every path that differs; None where absent."""
    return {path: (a.get(path), b.get(path)) for path in sorted(set(a) | set(b)) if a.get(path) != b.get(path)}


def render_delta(base: str, base_entries: dict[str, str], entries: dict[str, str]) -> str:
    lines = [f"base {base}"]
    for path, (_, new) in diff(base_entries, entries).items():
        lines.append(f"-{path}" if new is None else f"+{new}  {path}")
    return "\n".join(lines) + "\n"


def parse(text: str) -> tuple[str | None, dict[str, str], list[str]]:
    """(base or None, entries added or changed - all of them for a full manifest, removed paths)."""
    lines = [line for line in text.replace("\r\n", "\n").split("\n") if line]
    base = None
    if lines and lines[0].startswith("base "):
        base = lines[0][5:].strip()
        lines = lines[1:]
    entries: dict[str, str] = {}
    removed: list[str] = []
    for line in lines:
        if base is not None and line.startswith("-"):
            removed.append(line[1:])
            continue
        body = line[1:] if base is not None and line.startswith("+") else line
        sha, sep, path = body.partition("  ")
        if not sep or len(sha) != 64:
            raise ValueError(f"not a manifest line: {line!r}")
        entries[path] = sha
    return base, entries, removed


def manifest_path(change_dir: Path | str, hex_digest: str) -> Path:
    return Path(change_dir) / MANIFESTS / f"{hex_digest}{SUFFIX}"


def _disk_reader(change_dir: Path | str) -> Callable[[str], str | None]:
    folder = Path(change_dir) / MANIFESTS

    def read(name: str) -> str | None:
        path = folder / name
        return path.read_text(encoding="utf-8") if path.is_file() else None

    return read


def load(
    change_dir: Path | str, hex_digest: str, *, reader: Callable[[str], str | None] | None = None
) -> dict[str, str] | None:
    """The full manifest named by its digest, rebuilt along its `base` chain and checked; None
    when a file of the chain is missing or does not rebuild to its name."""
    read = reader or _disk_reader(change_dir)
    chain: list[tuple[str, dict[str, str], list[str]]] = []
    name = hex_digest
    while True:
        if len(chain) > _MAX_DEPTH:
            return None
        text = read(f"{name}{SUFFIX}")
        if text is None:
            return None
        try:
            base, entries, removed = parse(text)
        except ValueError:
            return None
        chain.append((name, entries, removed))
        if base is None:
            break
        name = base
    full: dict[str, str] = {}
    for index, (name, entries, removed) in enumerate(reversed(chain)):
        if index == 0:
            full = dict(entries)
        else:
            full.update(entries)
            for path in removed:
                full.pop(path, None)
        if digest(full) != name:
            return None
    return full


def store(change_dir: Path | str, entries: dict[str, str], *, base: str | None = None) -> str:
    """Write the manifest into the Change's `manifests/` (a difference to ``base`` when that one is
    there) unless it already is; return its digest."""
    from deltafuse.core.artifact_storage import atomic_create

    hex_digest = digest(entries)
    target = manifest_path(change_dir, hex_digest)
    if target.is_file():
        return hex_digest
    base_entries = load(change_dir, base) if base and base != hex_digest else None
    text = render_delta(str(base), base_entries, entries) if base_entries is not None else render(entries)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_create(target, text.encode("utf-8"))
    return hex_digest


def record_tree(
    product_root: Path | str,
    change_dir: Path | str,
    *,
    sections: Iterable[str] = SECTIONS,
    previous: dict[str, str] | None = None,
    overrides: dict[str, str] | None = None,
    write_set: dict | None = None,
) -> dict[str, str]:
    """Take the manifest of each section now, store it in the Change, return {section: digest}.

    ``previous`` is the tree the new manifests are written as differences to; by default the
    newest one in the Change's journal. ``overrides`` gives a path the digest the act is about to
    write (a status write records the tree with its new change.yaml).
    """
    from deltafuse.core.receipts import latest_tree, records

    sections = tuple(sections)
    if previous is None:
        previous = latest_tree(records(change_dir))
    now = compute(product_root, change_dir, sections, write_set=write_set)
    for rel, sha in (overrides or {}).items():
        for section in sections:
            if rel in now[section] or section_of(product_root, rel, change_dir) == section:
                now[section][rel] = sha
    return {section: store(change_dir, now[section], base=previous.get(section)) for section in sections}


def section_of(product_root: Path | str, rel: str, change_dir: Path | str | None = None) -> str | None:
    """The section a path belongs to, or None when no manifest covers it."""
    from fnmatch import fnmatch

    root = Path(product_root)
    rel = posix_relpath(str(rel).replace("\\", "/"))
    layout = product_layout(root)
    if layout.is_excluded(rel):
        return None
    if change_dir is not None:
        rel_dir = _rel_dir(root, Path(change_dir))
        if rel.startswith(rel_dir + "/"):
            tail = rel[len(rel_dir) + 1:]
            return None if tail == JOURNAL or tail.startswith((MANIFESTS + "/", SNAPSHOTS + "/")) else "change"
    if rel.startswith(BOOKKEEPING_PREFIXES):
        return None
    if rel.startswith("docs/spec/"):
        return "spec"
    if layout.is_code(rel) or any(fnmatch(rel, glob) for glob in OPS_ROOTS):
        return "code"
    if change_dir is not None and rel in _extra_code(root, change_dir, None):
        return "code"
    return None


def section_digests(
    product_root: Path | str, sections: Iterable[str] = EVIDENCE_SECTIONS, change_dir: Path | str | None = None
) -> dict[str, str]:
    """{section: digest} as the disk is now, nothing stored."""
    return {section: digest(entries) for section, entries in compute(product_root, change_dir, sections).items()}


def base_revision_of(tree: dict[str, str]) -> str:
    """The evidence freshness key: the code and specification manifests together (it replaced
    `compute_product_baseline_revision`, a hash of the same tree taken by a walk of its own)."""
    payload = f"code {tree.get('code', '')}\nspec {tree.get('spec', '')}\n"
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def base_revision(product_root: Path | str, change_dir: Path | str | None = None) -> str:
    """The freshness key of the tree now; a Change's own (``change_dir``) counts its write set's
    files outside the code roots, as its evidence records them."""
    return base_revision_of(section_digests(product_root, EVIDENCE_SECTIONS, change_dir))


def file_errors(name: str, reader: Callable[[str], str | None]) -> list[str]:
    """Why a file in a Change's `manifests/` is not the manifest its name says."""
    if not name.endswith(SUFFIX) or len(name) != 64 + len(SUFFIX):
        return [f"'{name}' is not named <sha256>{SUFFIX}"]
    hex_digest = name[: -len(SUFFIX)]
    if load("", hex_digest, reader=reader) is None:
        return [f"'{name}' does not rebuild to the manifest its name says (edited, or its base is missing)"]
    return []


def changed_paths(product_root: Path | str, change_dir: Path | str, before: dict[str, str],
                  sections: Iterable[str] = SECTIONS) -> list[str]:
    """Paths whose content differs between the tree recorded as ``before`` and the disk now."""
    now = compute(product_root, change_dir, sections)
    out: set[str] = set()
    for section in sections:
        old = load(change_dir, before[section]) if before.get(section) else {}
        out.update(diff(old or {}, now[section]))
    return sorted(out)


__all__ = [
    "SECTIONS", "EVIDENCE_SECTIONS", "section_files", "compute", "render", "digest", "diff", "render_delta",
    "parse", "load", "store", "record_tree", "section_digests", "base_revision", "base_revision_of",
    "file_errors", "changed_paths", "manifest_path", "posix_relpath",
]
