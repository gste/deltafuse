"""Archival engine for DeltaFuse Change packages."""

from __future__ import annotations
import datetime
import errno
import os
import shutil
from pathlib import Path
from typing import Any
import yaml
from deltafuse.core import receipts


class ArchivalError(Exception):
    """Raised when a Change package cannot be safely archived."""
    pass


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _move_package(cpath: Path, dest_dir: Path, product_root: Path) -> None:
    """Move the package in one step, or not at all (FL-15).

    An archive run from inside the Change directory on Windows exited 2 with
    WinError 32: `shutil.move` could not rename a directory that was a process's working
    directory, fell back to copying it, and then failed to delete the source - the package
    archived, an empty `docs/changes/<id>/` left behind. The Core leaves the directory itself
    first, and renames; a rename that fails moves nothing. Only a different volume is copied.
    """
    try:
        if _inside(Path.cwd().resolve(), cpath):
            os.chdir(product_root)
    except OSError:
        pass
    try:
        os.rename(cpath, dest_dir)
    except OSError as ex:
        if ex.errno == errno.EXDEV:
            shutil.move(str(cpath), str(dest_dir))
            return
        raise ArchivalError(
            f"Cannot move {cpath} to the archive ({ex}); nothing was archived. The directory is in use: "
            "leave it in every shell and editor (a terminal whose current directory is inside it holds "
            "it on Windows) and run `deltafuse done <change-dir>` again from the product root"
        ) from ex


def _other_active_refs(product_root: Path, archived: Path) -> set[str]:
    """Intake sources a Change still in docs/changes/ cites."""
    from deltafuse.core.context import posix_relpath

    out: set[str] = set()
    for change_file in (product_root / "docs" / "changes").glob("*/change.yaml"):
        if change_file.parent.resolve() == archived.resolve():
            continue
        try:
            data = yaml.safe_load(change_file.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - an unreadable package cites nothing we can read
            continue
        source = data.get("source") if isinstance(data, dict) else None
        for ref in (source.get("intake_refs") if isinstance(source, dict) else None) or []:
            if isinstance(ref, str):
                out.add(posix_relpath(ref))
    return out


def intake_moves(product_root: Path, change_data: dict[str, Any], change_dir: Path) -> list[tuple[Path, Path]]:
    """(source, archive target) of each intake source of the Change that goes to docs/archive/intake/
    with it (FL-14): a file or directory under docs/intake/ that `source.intake_refs` names, never
    over an existing archive entry, not while another active Change cites it, never Fuseback's
    working reports (A-7)."""
    from deltafuse.core.context import posix_relpath
    from deltafuse.core.product_layout import FUSEBACK_REPORTS

    root = Path(product_root).resolve()
    intake_root = root / "docs" / "intake"
    archive_root = root / "docs" / "archive" / "intake"
    fuseback = root / FUSEBACK_REPORTS
    source = change_data.get("source") if isinstance(change_data, dict) else None
    refs = (source.get("intake_refs") if isinstance(source, dict) else None) or []
    still_cited = _other_active_refs(root, change_dir)
    out: list[tuple[Path, Path]] = []
    for ref in refs:
        if not isinstance(ref, str) or not ref.strip():
            continue
        rel = posix_relpath(ref)
        try:
            src = (root / rel).resolve()
        except OSError:
            continue
        if src == intake_root or not _inside(src, intake_root) or not src.exists() or _inside(src, fuseback):
            continue
        if src.name.lower() in {"readme.md", ".gitkeep"} or rel in still_cited:
            continue
        target = archive_root / src.relative_to(intake_root)
        if not target.exists():
            out.append((src, target))
    return out


def _moved_paths(root: Path, moves: list[tuple[Path, Path]]) -> dict[str, str]:
    """`paths` of the intake moves, before they are made: each source file `deleted`, its copy by
    the content it will have."""
    out: dict[str, str] = {}
    for src, target in moves:
        files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
        for path in files:
            inside = path.relative_to(src).as_posix() if path != src else ""
            dest = target / inside if inside else target
            out[path.relative_to(root).as_posix()] = receipts.DELETED
            out[dest.relative_to(root).as_posix()] = receipts.file_digest(path)
    return out


def archive_change(change_path: Path | str) -> Path:
    """Close a Change into docs/archive/changes/<date>-<id>/ (3.4 П9: `done` after `converged`,
    `decide --close`; there is no `archive` command).

    The Change's records decide (core/gates.py): its `converged` gate is recorded, or the human
    closed it. The `archive` record goes into the Change's journal first - its `dest`, its `reason`
    (`converged` or the close status), and the intake sources it moves - then the directory is
    renamed in one step and the sources follow (FL-14). A rename that fails leaves the record: the
    Change is closed, and `deltafuse done <change-dir>` finishes the move (FL-15). The archive is
    never overwritten.
    """
    from deltafuse.core.fsm import find_repo_root
    from deltafuse.core.gates import GATES, fold

    cpath = Path(change_path).resolve()
    if not (cpath / "change.yaml").is_file():
        raise ArchivalError(f"Change directory does not exist: {cpath}")
    try:
        change_data = yaml.safe_load((cpath / "change.yaml").read_text(encoding="utf-8")) or {}
    except Exception as ex:  # noqa: BLE001
        raise ArchivalError(f"Failed to read change.yaml: {ex}") from ex
    root = find_repo_root(cpath).resolve()
    state = fold(cpath)
    cid = state.change_id
    if state.chain_errors:
        raise ArchivalError(f"Cannot archive Change '{cid}': its journal is damaged: {'; '.join(state.chain_errors)}")
    if state.archived is not None:
        dest_dir = root / str((state.archived.get("act") or {}).get("dest"))
        if dest_dir.exists():
            raise ArchivalError(f"Archive directory already exists: '{dest_dir.name}'; the move is not finished by hand")
        moves = intake_moves(root, change_data, cpath)
    else:
        if state.closed is None and state.current is not None:
            raise ArchivalError(
                f"Cannot archive Change '{cid}': its `converged` gate is not recorded (the last gate it holds is "
                f"{state.last_gate!r}) and the human did not close it (`deltafuse decide <change-dir> --close`)"
            )
        dest_dir = root / "docs" / "archive" / "changes" / f"{datetime.date.today().isoformat()}-{cid}"
        if dest_dir.exists():
            raise ArchivalError(
                f"Archive directory already exists: '{dest_dir.name}'. "
                "Overwriting historical archive records is strictly prohibited."
            )
        moves = intake_moves(root, change_data, cpath)
        reason = str((state.closed.get("act") or {}).get("status")) if state.closed is not None else GATES[-1]
        receipts.append(
            cpath, change=cid, kind="archive",
            act={"dest": dest_dir.relative_to(root).as_posix(), "from": cpath.relative_to(root).as_posix(),
                 "reason": reason},
            paths=_moved_paths(root, moves),
        )
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    _move_package(cpath, dest_dir, root)
    for src, target in moves:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(target))
        except OSError:
            continue  # the Change is archived either way; the source is still cited by it
    return dest_dir
