"""One run of the write leash: the result of a diff against the write sets of its Changes (3.4 П2).

`deltafuse leash`, the pre-commit hook, CI and the `<gate>.scope` requirement of every gate share it.
What is judged is the result only - the index against the merge-base with the main branch (the hook),
`base...head` (CI), the working tree against the same merge-base (`done`, `deltafuse leash <root>`) -
never the commits on the way: a commit mid-Change, `git revert`, `stash`, squash or rebase changes no
verdict (3.4-leash.md, owner's decision 1).
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any, Iterable, Sequence

from deltafuse.core.config import config_as_of
from deltafuse.core.layout import PathRefused, product_relpath
from deltafuse.core.lock import product_pin_errors
from deltafuse.core.leash import (
    CONFIG_REL,
    INDEX,
    INDEX_ENV,
    LOCK_REL,
    LeashError,
    _bytes_at,
    _install_note,
    active_changes,
    check_paths,
    config_at,
    config_guard_errors,
    git_dirty_paths,
    has_commit,
    installed_since,
    judged_base,
    load_baseline,
    load_leash_mode,
    merge_base,
    repository_layout_error,
    verdict_leash_mode,
)
from deltafuse.core.hook import hook_warning
from deltafuse.core.queue import load_product_root


def _skipped(root: Path, note: str, paths: list[str] | None = None) -> dict[str, Any]:
    return {"ok": True, "skipped": True, "mode": load_leash_mode(root), "base": None, "changes": [], "paths": paths or [],
            "violations": [], "warnings": [], "note": note}


def run_leash(
    target: Path | str,
    *,
    base: str | None = None,
    head: str | None = None,
    files: Sequence[str] | None = None,
    staged: bool | None = None,
    acting: Iterable[str] = (),
) -> dict[str, Any]:
    """The leash payload for `target` (a product root, or a directory in it).

    ``base`` (CI): judge ``base...head`` - the range ``head`` (a revision, else the working tree) adds
    since it left ``base``'s line. Without it the base is `judged_base`: the merge-base with the main
    branch. ``staged`` judges the index - what a commit records; it defaults to whether the pre-commit
    hook set INDEX_ENV. ``acting``: Change directories that act now whatever their journal says (the
    gate `done` is about to record).

    The payload is the whole answer and nothing is printed here: `warnings` (FW-13) and `note` (why a
    diff was not judged, or how its base was chosen) are for the caller to show.

    Raises `LeashError` when git cannot answer.
    """
    if staged is None:
        staged = os.environ.get(INDEX_ENV) == "1"
    if staged and not base and not files:
        head = INDEX
    target = Path(target).resolve()
    root = load_product_root(target)
    if (target / "change.yaml").is_file():
        # `deltafuse leash <change-dir>`: that Change acts, as at its gate.
        acting = [*acting, target.relative_to(Path(root).resolve()).as_posix()]
    layout_error = repository_layout_error(root)
    if layout_error is not None:
        raise LeashError(layout_error)  # FW-2
    pin_errors = product_pin_errors(root)
    if pin_errors:
        # FW-10: the hook and the leash judged by whatever Core was running, pinned or not.
        raise LeashError("this Core is not the one the product pins: " + "; ".join(pin_errors))
    in_hook = head == INDEX
    committed = has_commit(root)
    if not committed and not files:
        if in_hook:
            # FW-15: the first commit has nothing to be judged against, and it is the commit
            # `deltafuse leash` asks for ("make an initial commit of the installed scaffold").
            return _skipped(root, "first commit of this repository: nothing to judge it against")
        if _repository_without_commit(root) and not base:
            # O7: there is nothing to judge, and the answer says what is missing.
            return _skipped(root, "this repository has no commit yet, so there is nothing to judge a diff against; "
                            "make an initial commit of the installed scaffold (`git add -A` and `git commit`)")
    note = None
    if base:
        committed_head = head not in (None, INDEX)
        tip = head if committed_head else "HEAD"
        base = merge_base(root, base, tip)
        # D1: a range off a line without DeltaFuse is judged from the commit that installed it -
        # unless that commit is the range's head: then the range is the install, as before (the
        # working tree past HEAD is judged from HEAD).
        installed = installed_since(root, base, tip)
        if installed is not None and not (committed_head and installed == _commit_of(root, tip)):
            base, note = installed, _install_note("the base of this range", base, installed)
    elif committed:
        base, note = judged_base(root)
    if files:
        # FW-1: an absolute path, or one with `..`, matched no glob and so was never product code.
        try:
            dirty = list(dict.fromkeys(product_relpath(raw, root, resolve=True) for raw in files))
        except PathRefused as ex:
            raise LeashError(f"--file: {ex}") from None
        head = None
    else:
        dirty = git_dirty_paths(root, base=base, head=head, ignored=True)
    if base is not None and _bytes_at(root, LOCK_REL, head=base) is None:
        # The commit (or range) that installs DeltaFuse: its base is a repository without it, so
        # there is no baseline for the scaffold `init` wrote. A branch that already carries the pin
        # is judged from the commit that installed it (`installed_since`, D1), so only the install
        # itself gets here; removing the pin later is refused by the lock guard.
        return _skipped(root, "DeltaFuse is not installed at the base of this diff: nothing to judge it against", dirty)
    # df-leash #3: the tree is judged with its base's config - the mode and the code roots it may
    # not change for itself.
    base_config = config_at(root, base) if base is not None else None
    with config_as_of(root, base_config) if base_config is not None else contextlib.nullcontext():
        active = active_changes(root, base=base, head=head, dirty=dirty, acting=acting)
        errors = check_paths(dirty, product_root=root, base=base, head=head, baseline=load_baseline(root),
                             active=active)
    mode = verdict_leash_mode(root, base=base or "HEAD", head=head)
    if base_config is not None and CONFIG_REL in dirty:
        errors = config_guard_errors(root, base=base, head=head) + errors
    # FW-13: say that commits are not judged here. Not inside the hook (it is running), and not in
    # CI, where there is no hook to install and the leash job is the judge.
    warning = None if in_hook or os.environ.get("CI") else hook_warning(root, mode)
    payload = {
        "ok": not errors,
        "skipped": False,
        "mode": mode,
        "base": base,
        "changes": [change.change_id for change in active],
        "paths": dirty,
        "violations": errors,
        "warnings": [warning] if warning is not None else [],
    }
    if note:
        payload["note"] = note
    return payload


def _commit_of(root: Path, rev: str) -> str | None:
    """The commit a revision names, or None."""
    from deltafuse.core.leash import _git

    proc = _git(Path(root), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    found = (proc.stdout or "").strip()
    return found if proc.returncode == 0 and found else None


def _repository_without_commit(root: Path) -> bool:
    """A git repository whose HEAD is unborn (no git at all is LeashError's to say)."""
    from deltafuse.core.leash import _git

    return _git(Path(root), "rev-parse", "--git-dir").returncode == 0 and not has_commit(Path(root))


def scope_at_gate(change_path: Path, product_root: Path) -> dict[str, Any] | None:
    """The `<gate>.scope` fact: the working tree against the write sets, the Change whose gate is
    recorded acting; None when the leash is off.

    A product with no git, or no commit yet, cannot be judged: `checked: false` with the reason,
    rather than blocking a gate for something the Core cannot see (the hook has the same limit)."""
    from deltafuse.core.leash import _git

    root = Path(product_root)
    if _git(root, "rev-parse", "--git-dir").returncode != 0:
        mode = load_leash_mode(root)
        if mode == "off":
            return None
        return {"mode": mode, "checked": False, "violations": [], "reason": "this product has no git repository"}
    try:
        base = judged_base(root)[0] if has_commit(root) else None
    except OSError:
        base = None
    mode = verdict_leash_mode(root, base=base or "HEAD", head=None)
    if mode == "off":
        return None
    if base is None:
        return {"mode": mode, "checked": False, "violations": [],
                "reason": "this repository has no commit yet, so there is nothing to judge the Change against"}
    rel = Path(change_path).resolve().relative_to(root.resolve()).as_posix()
    try:
        payload = run_leash(root, staged=False, acting=[rel])
    except (LeashError, OSError) as ex:
        return {"mode": mode, "checked": False, "reason": str(ex), "violations": []}
    if payload.get("skipped"):
        return {"mode": mode, "checked": False, "reason": payload.get("note"), "violations": []}
    return {"mode": mode, "checked": True, "violations": list(payload["violations"])}
