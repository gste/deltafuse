"""Product installer and framework updater: `deltafuse init` and `init --force`."""

from __future__ import annotations
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple
import yaml
from deltafuse.core.adapters import (
    adapter_mode_from_mapping,
    install_adapter_skills,
    is_framework_uri,
    resolve_effective_adapter_mode,
)
from deltafuse.core.assets import manifest_identity_digest, resolve_assets, source_assets_root
from deltafuse.core.hasher import compute_framework_content_hash
from deltafuse.core.hook import sync_leash_hook
from deltafuse.core.leash import load_leash_mode, repository_layout_error
from deltafuse.core.lock import LEASH_MODES, format_lock_yaml, normalize_leash_mode


class InstallResult(NamedTuple):
    target_dir: Path
    version: str
    content_hash: str
    skills_installed: int
    adapter_mode: str
    agents_md_mode: str
    agents_md_target: Path | None
    # The `init` record in .deltafuse/receipts/ (3.4 П1): what this run wrote and moved.
    record: Path | None = None
    # The 3.3 journals moved to docs/archive/legacy-3.3/ by this run (the hard switch).
    moved_legacy: tuple[str, ...] = ()


class InstallationError(Exception):
    """Raised when product installation or upgrade fails."""
    pass


def _active_change_ids(target_root: Path) -> list[str]:
    """Change ids of the packages under docs/changes/ (fail-closed upgrade, C-02).

    3.4 П9 (section 6): a closed Change is always in the archive - closing moves it - so a Change is
    active by its place, not by a stored status: any package left in docs/changes/ is one. A status
    written by hand lifts nothing (df-gates #6), and a 3.3 Change closed but not archived counts too.
    """
    root = target_root / "docs" / "changes"
    if not root.is_dir():
        return []
    from deltafuse.core.gates import fold

    return [fold(path.parent).change_id for path in sorted(root.glob("*/change.yaml"))]


def _pending_transactions(target_root: Path) -> list[str]:
    """Writer transactions the 3.3 Core left open in its write-ahead log."""
    import json

    folder = target_root / ".deltafuse" / "journal"
    out: list[str] = []
    for record in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out.append(record.name)
            continue
        if not isinstance(data, dict) or data.get("state") not in ("committed", "cancelled", "ambiguous_stopped"):
            out.append(record.name)
    return out


def _legacy_sources(target_root: Path) -> list[str]:
    """What the hard switch moves to docs/archive/legacy-3.3/: the shared journals, the Writer's
    receipt files and the declaring snapshots of 3.3, product-relative."""
    from deltafuse.core import receipts

    out = [rel for rel in receipts.LEGACY_JOURNALS if (target_root / rel).is_file()]
    for folder in (receipts.PRODUCT_DIR, ".deltafuse/snapshots"):
        base = target_root / folder
        if not base.is_dir():
            continue
        for path in sorted(p for p in base.rglob("*") if p.is_file()):
            rel = path.relative_to(target_root).as_posix()
            if folder == receipts.PRODUCT_DIR and receipts.product_name_ok(path.name):
                continue  # a 3.4 record stays where it is
            out.append(rel)
    return out


def _move_legacy(target_root: Path, sources: list[str]) -> dict[str, str]:
    """Move each 3.3 record byte for byte under docs/archive/legacy-3.3/ (owner's decision 3);
    return the `paths` of the move (the source `deleted`, the copy by its digest)."""
    from deltafuse.core import receipts

    moved: dict[str, str] = {}
    for rel in sources:
        source = target_root / rel
        dest = target_root / receipts.LEGACY_HOME / rel.removeprefix(".deltafuse/")
        if dest.exists():
            raise InstallationError(
                f"Cannot move {rel} to {dest.relative_to(target_root).as_posix()}: it already exists; nothing "
                "older is ever overwritten"
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, dest)
        moved[rel] = receipts.DELETED
        moved[dest.relative_to(target_root).as_posix()] = receipts.file_digest(dest)
    for folder in (".deltafuse/snapshots", receipts.PRODUCT_DIR):
        base = target_root / folder
        if base.is_dir() and not any(base.rglob("*")):
            shutil.rmtree(base)
    return moved


# 3.4 П11: config keys nothing read. `init --force` takes them out of the text (`strip_removed_keys`).
REMOVED_CONFIG_KEYS: dict[str | None, tuple[str, ...]] = {
    None: ("paths",),
    "workflow": ("schema_version", "integrity_profile", "call_width", "auto_accept_decisions"),
    "project": ("capability_catalog",),
}
_KEY_LINE = re.compile(r"^( *)([A-Za-z_][A-Za-z0-9_-]*)[ \t]*:")


def strip_removed_keys(text: str) -> tuple[str, list[str]]:
    """config.yaml's text without the removed keys and what is nested under them; the keys taken out.

    Line by line, so that every other line - comments too - stays as the human wrote it. A key in flow
    style (`workflow: {call_width: x}`) is not found here: `validate_config` names it as unknown."""
    out: list[str] = []
    removed: list[str] = []
    section: str | None = None
    child_indent: int | None = None
    skip: int | None = None  # dropping the lines deeper than this indent: a removed key's value
    held: list[str] = []  # blank lines met while dropping: kept unless the value goes on after them
    for line in text.splitlines(keepends=True):
        body = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if skip is not None:
            if not body:
                held.append(line)
                continue
            if indent > skip:
                held = []
                continue
            skip = None
            out.extend(held)
            held = []
        match = _KEY_LINE.match(line)
        if match and not body.startswith("#"):
            depth, key = len(match.group(1)), match.group(2)
            if depth == 0:
                section, child_indent = key, None
                if key in REMOVED_CONFIG_KEYS[None]:
                    removed.append(key)
                    skip = 0
                    continue
            elif section is not None:
                child_indent = depth if child_indent is None else child_indent
                if depth == child_indent and key in REMOVED_CONFIG_KEYS.get(section, ()):
                    removed.append(f"{section}.{key}")
                    skip = depth
                    continue
        out.append(line)
    out.extend(held)
    return "".join(out), removed


TEMPLATE_MAPPINGS = [
    ("process/templates/.deltafuse/config.yaml", ".deltafuse/config.yaml"),
    ("process/templates/docs/intake/README.md", "docs/intake/README.md"),
    ("process/templates/docs/changes/README.md", "docs/changes/README.md"),
    ("process/templates/docs/spec/README.md", "docs/spec/README.md"),
    ("process/templates/docs/spec/context.md", "docs/spec/context.md"),
    ("process/templates/docs/spec/_capabilities.yaml", "docs/spec/_capabilities.yaml"),
    ("process/templates/docs/decisions/README.md", "docs/decisions/README.md"),
    ("process/templates/docs/decisions/DEC-0000-template.md", "docs/decisions/DEC-0000-template.md"),
    ("process/templates/docs/archive/README.md", "docs/archive/README.md"),
    ("process/templates/docs/archive/intake/README.md", "docs/archive/intake/README.md"),
    ("process/templates/docs/archive/changes/README.md", "docs/archive/changes/README.md"),
    ("process/templates/CHANGELOG.md", "CHANGELOG.md"),
    ("process/templates/.github/workflows/deltafuse-leash.yml", ".github/workflows/deltafuse-leash.yml"),
    # 3.4 П6 (owner's decision 10): its own workflow - `init --force` lays down a file that is missing, and leaves the
    # product's leash workflow as the product edited it.
    ("process/templates/.github/workflows/deltafuse-check.yml", ".github/workflows/deltafuse-check.yml"),
]

BRIDGE_BEGIN = "<!-- deltafuse:bridge -->"
BRIDGE_END = "<!-- /deltafuse:bridge -->"
BRIDGE = """<!-- deltafuse:bridge -->
## DeltaFuse

When work is explicitly run through DeltaFuse, load the installed DeltaFuse
`run` skill and follow `deltafuse next --json` and `deltafuse done`. DeltaFuse governs lifecycle
artifacts; repository rules continue to govern code, tests, security, and style.
<!-- /deltafuse:bridge -->
"""


def _effective_agents_path(target_root: Path) -> Path | None:
    """The override wins because it is the instruction file an agent will see."""
    override = target_root / "AGENTS.override.md"
    agents = target_root / "AGENTS.md"
    if override.is_file():
        return override
    if agents.is_file():
        return agents
    return None


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(name, path)
    except Exception:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def _bridge_agents(path: Path) -> None:
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    begins, ends = existing.count(BRIDGE_BEGIN), existing.count(BRIDGE_END)
    if begins != ends or begins > 1:
        raise InstallationError(
            f"Cannot add DeltaFuse bridge to {path.name}: damaged or ambiguous DeltaFuse bridge markers."
        )
    if begins == 1:
        start, end = existing.find(BRIDGE_BEGIN), existing.find(BRIDGE_END)
        if start > end:
            raise InstallationError(f"Cannot add DeltaFuse bridge to {path.name}: damaged DeltaFuse bridge markers.")
        return
    separator = "" if not existing or existing.endswith(("\n", "\r")) else "\n"
    _atomic_write(path, existing + separator + ("\n" if existing else "") + BRIDGE)


def _select_agents_mode(target_root: Path, requested: str | None) -> tuple[str, Path | None]:
    # `install` refuses an unknown `requested` before it touches the disk.
    effective = _effective_agents_path(target_root)
    mode = requested
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if mode is None:
        mode = "prompt" if interactive else "preserve"
    if mode == "prompt":
        if not interactive:
            raise InstallationError("--agents-md=prompt requires an interactive TTY.")
        target_name = effective.name if effective else "AGENTS.md (new)"
        print(f"Effective host instruction file: {target_name}")
        if (target_root / "AGENTS.override.md").is_file() and (target_root / "AGENTS.md").is_file():
            print("AGENTS.override.md takes precedence; changing AGENTS.md alone would not activate DeltaFuse.")
        print("[b] Add minimal bridge and preserve host rules; [p] leave unchanged (use /run or deltafuse next --json); [r] replace completely (removes host rules)")
        choice = input("Choose b, p, or r: ").strip().lower()
        mode = {"b": "bridge", "p": "preserve", "r": "replace"}.get(choice, "")
        if not mode:
            raise InstallationError("No valid AGENTS.md integration choice was made.")
    if mode == "replace" and effective is None:
        raise InstallationError("--agents-md=replace requires an existing effective host instruction file.")
    return mode, effective


def _apply_agents_policy(target_root: Path, requested: str | None, framework_root: Path, bundle_assets: Path | None) -> tuple[str, Path | None]:
    mode, effective = _select_agents_mode(target_root, requested)
    if mode == "preserve":
        return mode, effective
    if mode == "bridge":
        target = effective or target_root / "AGENTS.md"
        _bridge_agents(target)
        return mode, target
    assert effective is not None
    template = (framework_root / ("templates/AGENTS.md" if bundle_assets is not None else "process/templates/AGENTS.md")).read_text(encoding="utf-8")
    if sys.stdin.isatty() and sys.stdout.isatty():
        import difflib
        print("".join(difflib.unified_diff(effective.read_text(encoding="utf-8").splitlines(True), template.splitlines(True), fromfile=str(effective), tofile="DeltaFuse template")))
        if input("Replace this host instruction file? Type replace: ").strip() != "replace":
            raise InstallationError("AGENTS.md replacement cancelled.")
    _atomic_write(effective, template)
    return mode, effective

DIRECTORIES_TO_CREATE = [
    ".deltafuse",
    "docs/intake",
    "docs/changes",
    "docs/spec",
    "docs/decisions",
    "docs/archive/intake",
    "docs/archive/changes",
]

VERSION_TEMPLATE_MARKER = "0.0.0 # deltafuse:version-template"


def _render_version_markers(content: str, version: str) -> str:
    return content.replace(VERSION_TEMPLATE_MARKER, version)


def _copy_template_file(
    framework_root: Path, target_root: Path, src_rel: str, dst_rel: str, version: str
) -> bool:
    """Copies template file to target if target does not already exist. Returns True if created."""
    src = framework_root / src_rel
    dst = target_root / dst_rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return False
    content = src.read_text(encoding="utf-8")
    if VERSION_TEMPLATE_MARKER in content:
        _atomic_write(dst, _render_version_markers(content, version))
    else:
        shutil.copyfile(src, dst)
    return True


def _replace_config_source(config_content: str, source: str) -> str:
    if re.search(r"(?m)^\s{2}source:\s*\S+\s*$", config_content):
        return re.sub(
            r"(?m)^(\s{2}source:\s*)\S+(\s*)$",
            f"\\g<1>{source}\\g<2>",
            config_content,
            count=1,
        )
    return config_content


def install(
    target_dir: Path | str = ".",
    force: bool = False,
    framework_root: Path | str | None = None,
    agents_md: str | None = None,
) -> InstallResult:
    """
    Installs or updates DeltaFuse product layout in target_dir.
    """
    if agents_md is not None and agents_md not in {"prompt", "bridge", "preserve", "replace"}:
        raise InstallationError("Invalid --agents-md value; expected prompt, bridge, preserve, or replace.")
    target_root = Path(target_dir).resolve()
    layout_error = repository_layout_error(target_root)
    if layout_error is not None:
        raise InstallationError(layout_error)  # FW-2, before anything is written
    target_root.mkdir(parents=True, exist_ok=True)

    bundle_assets: Path | None
    if framework_root is None:
        checkout = source_assets_root()
        if checkout is not None:
            # Source checkout (dev, nested vendor tree): canonical process/.
            framework_root = checkout.parent
            bundle_assets = None
        else:
            # DF3-005: pure wheel install — the immutable bundle root stands
            # in for the checkout and the lock pins the bundle manifest digest.
            framework_root = resolve_assets("templates").parent
            bundle_assets = framework_root
    else:
        framework_root = Path(framework_root)
        if not framework_root.is_absolute():
            framework_root = target_root / framework_root
        framework_root = Path(os.path.abspath(str(framework_root)))
        bundle_assets = None

    if bundle_assets is None:
        version_file = framework_root / "VERSION"
        if not version_file.is_file():
            raise InstallationError(f"VERSION file not found in framework root: {framework_root}")
        version = version_file.read_text(encoding="utf-8").strip()
        content_hash = compute_framework_content_hash(framework_root)
    else:
        from importlib.metadata import version as _package_version

        version = _package_version("deltafuse")
        manifest_path = bundle_assets / "manifest.json"
        if not manifest_path.is_file():
            raise InstallationError("deltafuse asset bundle is incomplete: manifest.json missing")
        content_hash = manifest_identity_digest(manifest_path)

    lock_path = target_root / ".deltafuse" / "lock.yaml"
    if lock_path.is_file():
        lock_text = lock_path.read_text(encoding="utf-8")
        lock_differs = f"content_hash: sha256:{content_hash}" not in lock_text
        if lock_differs and not force:
            raise InstallationError("A different DeltaFuse lock already exists. Rerun with --force for an explicit upgrade.")
        if lock_differs and force:
            # DF3-005 / C-02 fail-closed upgrade: a pin revision change never
            # silently invalidates active Change evidence stamps.
            active = _active_change_ids(target_root)
            if active:
                from deltafuse.core import receipts as _receipts

                if _receipts.legacy_journals(target_root):
                    # A 3.3 product: its Changes are finished with the Core it pins, in that Core's words.
                    how = (
                        "finish each with the Core the product pins and `deltafuse archive <change-dir>`, or have "
                        "the human close it - `deltafuse decide <change-dir> --close --status rejected|superseded "
                        "--note \"<why>\"`, then `deltafuse archive <change-dir>`"
                    )
                else:
                    how = (
                        "finish each (`deltafuse done <change-dir>` closes a converged Change to the archive), or "
                        "have the human close it - `deltafuse decide <change-dir> --close --status "
                        "rejected|superseded --note \"<why>\"` moves it to the archive"
                    )
                raise InstallationError(
                    "Fail-closed upgrade: framework pin differs while active Changes "
                    f"exist in docs/changes/ ({', '.join(sorted(active))}): {how}; then upgrade. A Change is "
                    "not carried across on the fly - evidence stamps are never re-signed."
                )

    # 3.4 П3 hard switch (section 11): `workflow.test_commands` / `evidence_timeout` become
    # `workflow.tests`. Judged before anything is moved or written: a refusal leaves the product as it was.
    from deltafuse.core.migrate_tests import rewrite_config_text

    old_config = target_root / ".deltafuse" / "config.yaml"
    tests_migration: tuple[str, list[str]] | None = None
    if old_config.is_file():
        migrated, notes, migrate_errors = rewrite_config_text(old_config.read_text(encoding="utf-8"), target_root)
        if migrate_errors:
            raise InstallationError("; ".join(migrate_errors))
        if notes:
            if not force:
                raise InstallationError(
                    "workflow.test_commands / workflow.evidence_timeout were removed in 3.4; rerun with --force to "
                    "write workflow.tests in their place")
            tests_migration = (migrated, notes)

    # 3.4 П1 hard switch: the 3.3 shared journals, receipt files and snapshots go to the archive
    # as they are, and the Writer's 3.3 write-ahead log is finished or refused first.
    from deltafuse.core import receipts

    legacy = _legacy_sources(target_root)
    if legacy:
        pending = _pending_transactions(target_root)
        if pending:
            raise InstallationError(
                "The Artifact Writer of the Core this product pins left transactions open in "
                f".deltafuse/journal/ ({', '.join(pending)}); finish them with that Core (any `deltafuse "
                "artifact write` does), then upgrade"
            )
    watched = sorted({".gitignore", ".deltafuse/config.yaml", ".deltafuse/lock.yaml", "AGENTS.md",
                      "AGENTS.override.md", *(dst for _, dst in TEMPLATE_MAPPINGS)})
    before = {rel: receipts.file_digest(target_root / rel) for rel in watched}
    # What this run sees before it writes: the record vouches for a path only over these bytes (3.4 П11).
    before.update({rel: receipts.file_digest(target_root / rel) for rel in legacy})
    moved = _move_legacy(target_root, legacy) if legacy else {}
    if (target_root / ".deltafuse" / "journal").is_dir():
        # 3.4 П10: the Writer keeps no transaction journal any more (one file, one `write` record); the
        # local write-ahead log of earlier Cores goes (not in git since B-12; a 3.3 one is closed, above).
        shutil.rmtree(target_root / ".deltafuse" / "journal")

    # Create target directories
    for d in DIRECTORIES_TO_CREATE:
        (target_root / d).mkdir(parents=True, exist_ok=True)

    # Append DeltaFuse-generated artifacts to host project .gitignore
    gitignore_path = target_root / ".gitignore"
    gitignore_entries = [
        ".deltafuse/hooks/",
        # Per-clone bookkeeping (audit 3, B-12): Writer inputs and runner reports. Receipts stay tracked.
        ".deltafuse/tmp/",
        ".agents/skills/",
        ".cursor/skills/",
        ".gemini/skills/",
    ]
    gitignore_content = gitignore_path.read_text(encoding="utf-8") if gitignore_path.is_file() else ""
    new_entries = [entry for entry in gitignore_entries if entry not in gitignore_content]
    if new_entries:
        kept = gitignore_content.rstrip()
        gitignore_path.write_text(
            (kept + "\n" if kept else "") + "\n".join(new_entries) + "\n", encoding="utf-8", newline="\n"
        )

    config_path = target_root / ".deltafuse" / "config.yaml"
    config_existed = config_path.is_file()
    if config_existed:
        config_content = config_path.read_text(encoding="utf-8")
        rendered_config = _render_version_markers(config_content, version)
        if rendered_config != config_content:
            _atomic_write(config_path, rendered_config)

    # Host instructions are never a normal template: choose their policy explicitly.
    agents_md_mode, agents_md_target = _apply_agents_policy(target_root, agents_md, framework_root, bundle_assets)

    # Copy product-owned template files.
    for src_rel, dst_rel in TEMPLATE_MAPPINGS:
        if bundle_assets is not None:
            src_rel = src_rel.replace('process/templates/', 'templates/', 1)
        _copy_template_file(framework_root, target_root, src_rel, dst_rel, version)

    # Read once: nothing below writes config.yaml before the version/source update.
    config_text = config_path.read_text(encoding="utf-8") if config_path.is_file() else None
    if config_text is not None and config_existed and tests_migration is not None:
        # The version markers above touched only `version:` lines; translate the text as it is now.
        migrated, notes, _ = rewrite_config_text(config_text, target_root)
        _atomic_write(config_path, migrated)
        config_text = migrated
        for note in notes:
            print(f"deltafuse init: {note}", file=sys.stderr)
    if config_text is not None and config_existed and force:
        # 3.4 П11 (owner's decision 1): the keys nothing read leave config.yaml here, and the `init` record
        # vouches for that; `validate_config` refuses them afterwards as unknown keys.
        stripped, removed = strip_removed_keys(config_text)
        if removed:
            _atomic_write(config_path, stripped)
            config_text = stripped
            print(f"deltafuse init: removed from .deltafuse/config.yaml (nothing read them): {', '.join(removed)}",
                  file=sys.stderr)
    adapter_roots: list[str] = []
    config_dict: dict = {}
    if config_text is not None:
        try:
            loaded = yaml.safe_load(config_text) or {}
            if isinstance(loaded, dict):
                config_dict = loaded
            adapters_section = config_dict.get("adapters", {})
            if isinstance(adapters_section, dict):
                roots = adapters_section.get("roots", [])
                if isinstance(roots, list):
                    adapter_roots = [str(r).strip() for r in roots if r]
        except Exception:
            pass

    workflow_section = config_dict.get("workflow")
    if workflow_section is not None and not isinstance(workflow_section, dict):
        raise InstallationError("Invalid .deltafuse/config.yaml workflow: workflow must be a mapping")
    raw_leash = (workflow_section or {}).get("leash")
    if raw_leash is not None and normalize_leash_mode(raw_leash) is None:
        raise InstallationError(
            f"Invalid .deltafuse/config.yaml workflow: leash must be one of {', '.join(sorted(LEASH_MODES))}; "
            f"got {raw_leash!r}"
        )

    requested_adapter_mode, adapter_mode_errors = adapter_mode_from_mapping(config_dict)
    if adapter_mode_errors:
        raise InstallationError("Invalid .deltafuse/config.yaml adapters: " + "; ".join(adapter_mode_errors))

    adapter_mode, nested_relposix = resolve_effective_adapter_mode(
        requested_adapter_mode, framework_root, target_root
    )
    if requested_adapter_mode == "link" and not nested_relposix:
        raise InstallationError(
            "adapters.mode is link but the framework checkout is not inside the product "
            "(use a git submodule or vendor path, or set adapters.mode to copy)."
        )

    source_match = re.search(r"(?m)^\s{2}source:\s*(\S+)\s*$", config_text or "")
    config_source = source_match.group(1) if source_match else None

    if adapter_mode == "link" and nested_relposix:
        effective_source = nested_relposix
    elif config_source and not is_framework_uri(config_source):
        effective_source = config_source
    else:
        effective_source = f"deltafuse://v{version}"

    if config_text is not None:
        config_content = config_text
        dirty = False
        if not config_existed or force:
            if not re.search(r"(?m)^\s{2}version:\s*\S+\s*$", config_content):
                raise InstallationError(
                    "Cannot update framework version: .deltafuse/config.yaml has no indented version field."
                )
            config_content = re.sub(
                r"(?m)^(\s{2}version:\s*)\S+(\s*)$",
                f"\\g<1>{version}\\g<2>",
                config_content,
                count=1,
            )
            dirty = True
        if adapter_mode == "link" or (not config_existed or force):
            updated = _replace_config_source(config_content, effective_source)
            if updated != config_content:
                config_content = updated
                dirty = True
        if not config_existed:
            # 3.4 П3: the Core builds every test run from the human's templates; a new product gets the
            # templates of the build it has (`pom.xml` - Maven, a Gradle build - Gradle, else pytest).
            from deltafuse.core.test_runs import default_templates_yaml

            block = "workflow:\n" + default_templates_yaml(target_root).rstrip("\n")
            updated = re.sub(r"(?m)^workflow:[ \t]*$", lambda _m: block, config_content, count=1)
            if updated != config_content:
                config_content = updated
                dirty = True
        if dirty:
            config_path.write_text(config_content, encoding="utf-8")

    def write_lock(source: str) -> None:
        lock_yaml = format_lock_yaml(version=version, source=source, content_hash=content_hash)
        lock_path.write_text(lock_yaml, encoding="utf-8")

    write_lock(effective_source)

    if not adapter_roots:
        adapter_roots = [".agents/skills", ".cursor/skills", ".gemini/skills"]

    skills_dir = None if bundle_assets is None else framework_root / 'skills'
    total_skills = 0
    actual_mode = adapter_mode
    for root_rel in adapter_roots:
        installed, used = install_adapter_skills(
            framework_root=framework_root,
            skills_dir=skills_dir,
            target_root=target_root,
            adapter_rel=root_rel,
            version=version,
            content_hash=content_hash,
            mode=adapter_mode,
            nested_relposix=nested_relposix,
        )
        total_skills += installed
        if used != "link":
            actual_mode = "copy"

    if adapter_mode == "link" and actual_mode == "copy":
        if requested_adapter_mode == "link":
            raise InstallationError(
                "Could not create skill symlinks. On Windows enable Developer Mode, or set adapters.mode to copy."
            )
        effective_source = f"deltafuse://v{version}"
        if config_path.is_file():
            config_path.write_text(
                _replace_config_source(config_path.read_text(encoding="utf-8"), effective_source),
                encoding="utf-8",
            )
        # The lock written above named the link source; the fallback copies, so re-pin it.
        write_lock(effective_source)

    # The hook follows the stricter of the mode on the disk and the committed one (3.4 П11): a mode relaxed and
    # not yet committed does not take the hook away from the commit that relaxes it.
    from deltafuse.core.leash import verdict_leash_mode

    try:
        hook_mode = verdict_leash_mode(target_root, base="HEAD", head=None)
    except Exception:  # noqa: BLE001 - no git: the file on disk is all there is
        hook_mode = load_leash_mode(target_root)
    sync_leash_hook(target_root, hook_mode)

    # The `init` record: what this run wrote and moved, so the commit of an upgrade passes the
    # leash by it - no `--no-verify` (3.4 П1; .gitignore lines 3.3.14 added were refused by its
    # own hook). `was`: each path as this run found it - the record vouches for its bytes only where
    # the base of the diff holds those (3.4 П11, П6's `over`).
    written = dict(moved)
    for rel in watched:
        now = receipts.file_digest(target_root / rel)
        if now != before[rel]:
            written[rel] = now
    record_path = None
    if written:
        was = {rel: before.get(rel, receipts.DELETED) for rel in written}
        record_path, _ = receipts.write_product_record(
            target_root, kind="init", act={"version": version, "content_hash": content_hash, "was": was},
            paths=written, by="human",
        )

    return InstallResult(
        target_dir=target_root,
        version=version,
        content_hash=content_hash,
        skills_installed=total_skills,
        adapter_mode=actual_mode,
        agents_md_mode=agents_md_mode,
        agents_md_target=agents_md_target,
        record=record_path,
        moved_legacy=tuple(legacy),
    )
