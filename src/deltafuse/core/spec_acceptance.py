"""What the Core itself knows about a Change's specification: its sections at `new`, the difference since,
the text accepted.

Audit 2026-11 (FL-1, FL-13). Two gates rested on labels the Worker writes: "the specification
is unchanged" was read from `intent: bugfix` and an absent spec-delta.md, and the human's
acceptance covered the bytes of spec-delta.md only - anchors, not the requirement text behind
them. A feature relabelled `bugfix` added its requirement to `docs/spec/**` and converged with no
Human Gate; an accepted requirement was rewritten in Decompose and converged as accepted.

3.4 П10 (section 2.4, owner's decision 2): the difference a Change makes to the specification is
computed, not listed by the Worker.

- `deltafuse new` writes the base: its `write` record (the one that vouches for the scaffold) carries an
  `anchors` section in its manifest tree: `{<file>#<anchor>: sha256 of the section's text}` over
  `docs/spec/**` (the catalogue left out), and for each file one more entry keyed by the file's path -
  the text no anchored section holds (a file without anchors is that one entry, its whole text). The
  text is the product's `HEAD` (`git show HEAD:<path>`); without git, or for a file `HEAD` does not
  hold, the disk's (3.4 П4, question 2 with П5's question 7): an edit of the specification after
  `new`, committed or not, and one not committed before it are the Change's difference; one committed
  before `new` is its base.
- The difference is the sections now against that base: `added` (not there at `new`), `removed`
  (gone), `modified` (another digest). The human's allowance (`decide --allow`, 3.4 П2) that names a
  specification file after `new` carries that file's sections as they were then, and they are the
  file's base from that moment: the human's edit is not the Change's. Allowances are applied each after
  the ones it saw (`over`, 3.4 П6), not by their time. A section whose text another
  Change's standing accepted specification records (`act.delta`) is that Change's, not this one's
  (two Changes merged into one tree).
- `decide --spec --status accepted` records the difference (`act.delta`) and the digests of every
  section it and the slices cite (`spec_sections`, owner decision R3); the verdict stands while both
  are what the disk says.

Digests are taken over text with CRLF folded to LF, so a checkout under `core.autocrlf` reads as
the same specification.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Iterable

SPEC_ROOT = "docs/spec"
CATALOG = "docs/spec/_capabilities.yaml"
MISSING = "missing"
REMOVED = "removed"
ANCHORS = "anchors"  # the section of the `new` record's tree

_HEADING = re.compile(r"^(#{1,6})[ \t]+\S")
_FENCE = re.compile(r"^[ \t]*(```|~~~)")


def _section_span(lines: list[str], anchor: str) -> tuple[int, int] | None:
    """[start, end) of the section that holds `anchor`: from its heading to the next heading of the
    same or a higher level. An anchor outside any heading (an id in running text, an HTML anchor
    before the first heading) takes the nearest heading above it, or the text up to the first
    heading."""
    token = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(anchor)}(?![A-Za-z0-9_-])")
    headings: list[tuple[int, int]] = []  # (line index, level), fenced code left out
    fenced = False
    for index, line in enumerate(lines):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        match = None if fenced else _HEADING.match(line)
        if match:
            headings.append((index, len(match.group(1))))
    hit = next((i for i, _ in headings if token.search(lines[i])), None)
    if hit is None:
        hit = next((i for i, line in enumerate(lines) if token.search(line)), None)
        if hit is None:
            return None
    above = [(i, level) for i, level in headings if i <= hit]
    if not above:
        return 0, headings[0][0] if headings else len(lines)
    start, level = above[-1]
    end = next((i for i, lvl in headings if i > start and lvl <= level), len(lines))
    return start, end


def _text_digest(lines: list[str]) -> str:
    text = "\n".join(line.rstrip() for line in lines).strip("\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _lines(data: bytes) -> list[str]:
    return data.replace(b"\r\n", b"\n").decode("utf-8", errors="replace").split("\n")


def section_digest(product_root: Path | str, spec_ref: str) -> str:
    """Digest of the text a spec reference cites: its section, or the whole file without an anchor.

    `missing` when the file or the anchor is not there.
    """
    file_part, _, anchor = str(spec_ref).partition("#")
    path = Path(product_root) / file_part.strip()
    try:
        data = path.read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return MISSING
    anchor = anchor.strip()
    if not anchor:
        return hashlib.sha256(data).hexdigest()
    lines = _lines(data)
    span = _section_span(lines, anchor)
    if span is None:
        return MISSING
    return _text_digest(lines[span[0]:span[1]])


def section_digests(product_root: Path | str, spec_refs: Iterable[Any]) -> dict[str, str]:
    refs = sorted({ref.strip().replace("\\", "/") for ref in spec_refs if isinstance(ref, str) and ref.strip()})
    return {ref: section_digest(product_root, ref) for ref in refs}


def changed_sections(product_root: Path | str, accepted: dict[str, Any]) -> list[str]:
    """References whose text no longer is what the acceptance recorded."""
    return [
        ref
        for ref, digest in sorted(accepted.items())
        if isinstance(ref, str) and section_digest(product_root, ref) != digest
    ]


# --- the sections of the specification ---------------------------------------------------------


def anchor_files(product_root: Path | str) -> list[str]:
    """The specification files whose sections a Change's difference is taken over: `docs/spec/**`
    without the catalogue of capabilities (its entries have records of their own)."""
    from deltafuse.core.product_layout import product_layout

    return [rel for rel in product_layout(Path(product_root)).spec_files() if rel != CATALOG]


def is_anchor_file(rel: str) -> bool:
    rel = str(rel).replace("\\", "/")
    return rel.startswith(SPEC_ROOT + "/") and rel != CATALOG


def file_sections(rel: str, data: bytes) -> dict[str, str]:
    """`{<rel>#<anchor>: digest}` of every anchored section of one file, and `{<rel>: digest}` of the
    text outside them (the whole text of a file without anchors)."""
    from deltafuse.core.integrity import spec_anchors_in

    lines = _lines(data)
    text = "\n".join(lines)
    out: dict[str, str] = {}
    covered: set[int] = set()
    for anchor in sorted(spec_anchors_in(text)):
        span = _section_span(lines, anchor)
        if span is None:
            continue
        out[f"{rel}#{anchor}"] = _text_digest(lines[span[0]:span[1]])
        covered.update(range(*span))
    out[rel] = _text_digest([line for i, line in enumerate(lines) if i not in covered])
    return out


def sections_now(product_root: Path | str, files: Iterable[str] | None = None) -> dict[str, str]:
    """The sections of the specification as the disk holds them now."""
    root = Path(product_root)
    out: dict[str, str] = {}
    for rel in anchor_files(root) if files is None else files:
        try:
            data = (root / rel).read_bytes()
        except OSError:
            continue
        out.update(file_sections(rel, data))
    return out


def of_file(sections: dict[str, str], rel: str) -> dict[str, str]:
    return {ref: d for ref, d in sections.items() if ref == rel or ref.startswith(rel + "#")}


def _head_blobs(product_root: Path) -> dict[str, bytes]:
    """`{<rel>: bytes}` of every specification file the product's `HEAD` holds; empty without git or a commit."""
    import subprocess

    def git(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess | None:
        try:
            done = subprocess.run(["git", *args], cwd=product_root, input=stdin, capture_output=True, check=False)
        except OSError:
            return None
        return done if done.returncode == 0 else None

    listed = git("ls-tree", "-r", "-z", "--name-only", "HEAD", "--", SPEC_ROOT)
    names = [n for n in (listed.stdout.decode("utf-8", "replace").split("\0") if listed else []) if is_anchor_file(n)]
    prefix = git("rev-parse", "--show-prefix") if names else None
    if prefix is None:
        return {}
    where = prefix.stdout.decode("utf-8", "replace").strip()
    batch = git("cat-file", "--batch", stdin="".join(f"HEAD:{where}{n}\n" for n in names).encode("utf-8"))
    if batch is None:
        return {}
    out: dict[str, bytes] = {}
    data, at = batch.stdout, 0
    for name in names:
        end = data.find(b"\n", at)
        if end < 0:
            break
        head = data[at:end].split()
        if len(head) != 3 or head[1] != b"blob":
            at = end + 1  # `<object> missing`
            continue
        size = int(head[2])
        out[name] = data[end + 1:end + 1 + size]
        at = end + 1 + size + 1
    return out


def committed_sections(product_root: Path | str) -> dict[str, str]:
    """The sections of the specification as the product's `HEAD` holds them; a file `HEAD` does not hold,
    or every file without git, as the disk holds it (the base `deltafuse new` records)."""
    from deltafuse.core.product_layout import product_layout

    root = Path(product_root)
    layout = product_layout(root)
    head = {rel: data for rel, data in _head_blobs(root).items() if not layout.is_excluded(rel)}
    out: dict[str, str] = {}
    for rel in sorted(set(anchor_files(root)) | set(head)):
        data = head.get(rel)
        if data is None:
            try:
                data = (root / rel).read_bytes()
            except OSError:
                continue
        out.update(file_sections(rel, data))
    return out


def record_anchors(product_root: Path | str, change_dir: Path | str) -> str:
    """Store the base sections as a manifest of the Change (`manifests/`); its digest goes into the tree
    of the `write` record `deltafuse new` appends, as `anchors`."""
    from deltafuse.core import manifest

    return manifest.store(change_dir, committed_sections(product_root))


# --- the difference -----------------------------------------------------------------------------


def base_record(change_dir: Path | str) -> dict[str, Any] | None:
    """The record the Change's difference is taken from: the first `write` record whose tree holds
    `anchors` - `deltafuse new`'s. None for a Change an earlier Core opened (its `intake` gate held them)."""
    from deltafuse.core import receipts

    for row in receipts.records(change_dir):
        if row.get("kind") == "write" and isinstance((row.get("tree") or {}).get(ANCHORS), str):
            return row
    return None


def base_sections(change_dir: Path | str, product_root: Path | str) -> dict[str, str] | None:
    """The sections the Change's difference is taken against: those `deltafuse new` recorded, with each
    specification file a later allowance of the human names taken as the allowance recorded it. None
    when no record of the Change holds them."""
    from deltafuse.core import manifest, receipts

    change_dir = Path(change_dir)
    opened = base_record(change_dir)
    if opened is None:
        return None
    base = manifest.load(change_dir, opened["tree"][ANCHORS])
    if base is None:
        return None
    since = str(opened.get("ts") or "")
    from deltafuse.core.check import allowances

    for row in allowances(product_root):  # each after the allowances it saw (3.4 П6)
        if str(row.get("ts") or "") < since:
            continue
        recorded = (row.get("act") or {}).get(ANCHORS)
        recorded = recorded if isinstance(recorded, dict) else {}
        for rel in row.get("paths") or {}:
            if not is_anchor_file(rel):
                continue
            base = {ref: d for ref, d in base.items() if not (ref == rel or ref.startswith(rel + "#"))}
            base.update({ref: str(d) for ref, d in of_file(recorded, rel).items()})
    return base


def accepted_elsewhere(product_root: Path | str, change_id: str | None) -> dict[str, set[str]]:
    """Section -> the digests the standing accepted specification of another Change records for it."""
    from deltafuse.core import receipts
    from deltafuse.core.gates import fold

    out: dict[str, set[str]] = {}
    for other, folder in receipts.change_dirs(product_root):
        if other == change_id:
            continue
        row = fold(folder).spec_verdict()
        act = (row or {}).get("act") or {}
        if act.get("decision") != "accepted" or not receipts.intact(row):
            continue
        for ref, digest in (act.get("delta") or {}).items() if isinstance(act.get("delta"), dict) else []:
            out.setdefault(str(ref), set()).add(str(digest))
    return out


def difference(change_dir: Path | str, product_root: Path | str | None = None) -> dict[str, str] | None:
    """The Change's difference to the specification: `{section: its digest now, or 'removed'}` for every
    section added, modified or removed since its base. None when the base is not recorded."""
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.gates import fold

    change_dir = Path(change_dir)
    root = Path(product_root) if product_root is not None else find_repo_root(change_dir)
    base = base_sections(change_dir, root)
    if base is None:
        return None
    now = sections_now(root)
    out: dict[str, str] = {}
    for ref in sorted(set(base) | set(now)):
        if base.get(ref) != now.get(ref):
            out[ref] = now.get(ref, REMOVED)
    if out:
        elsewhere = accepted_elsewhere(root, fold(change_dir).change_id)
        out = {ref: d for ref, d in out.items() if d not in elsewhere.get(ref, set())}
    return out


def how(change_dir: Path | str, diff: dict[str, str], product_root: Path | str | None = None) -> dict[str, str]:
    """Section -> `added`, `modified` or `removed`."""
    from deltafuse.core.fsm import find_repo_root

    root = Path(product_root) if product_root is not None else find_repo_root(Path(change_dir))
    base = base_sections(change_dir, root) or {}
    return {ref: (REMOVED if d == REMOVED else "modified" if ref in base else "added") for ref, d in diff.items()}


def described(change_dir: Path | str, diff: dict[str, str], product_root: Path | str | None = None) -> list[str]:
    """`<section> (added|modified|removed)` per entry, for a message."""
    return [f"{ref} ({word})" for ref, word in how(change_dir, diff, product_root).items()]


def changed_refs(diff: dict[str, str] | None) -> set[str]:
    """The sections a task may cite as this Change's (added or modified), and their files."""
    out: set[str] = set()
    for ref, digest in (diff or {}).items():
        if digest == REMOVED:
            continue
        out.add(ref)
        out.add(ref.split("#", 1)[0])
    return out


def cited_spec_refs(change_path: Path | str, diff: dict[str, str] | None = None) -> list[str]:
    """Every reference the human's acceptance covers: what the difference adds or modifies (anchored
    sections), and the `spec_refs` of the Change's slices."""
    from deltafuse.core.frontmatter import iter_frontmatter

    change_path = Path(change_path)
    refs: list[Any] = [ref for ref, d in (diff or {}).items() if d != REMOVED and "#" in ref]
    for _, slice_meta in iter_frontmatter(change_path / "slices"):
        raw = slice_meta.get("spec_refs")
        refs += raw if isinstance(raw, list) else []
    return sorted({ref.strip().replace("\\", "/") for ref in refs if isinstance(ref, str) and ref.strip()})
