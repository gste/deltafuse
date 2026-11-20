"""Deterministic Change scaffolding and derived child indexing (AW-14).

``deltafuse new <change-id>`` creates a minimal, schema-valid Change package.
``update_change_child_index`` updates change.yaml child lists (tasks, slices,
decisions, deltas) from actual child artifacts on disk under ProductMutationLock.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.artifact_codec import strict_encode_yaml
from deltafuse.core.artifact_lock import ProductMutationLock
from deltafuse.core.artifact_reader import strict_read_artifact, strict_parse_yaml
from deltafuse.core.artifact_registry import ArtifactRegistry
from deltafuse.core.artifact_storage import atomic_replace
from deltafuse.core.fsm import find_repo_root

VALID_ROUTES = ("code", "docs", "ops")
CHANGE_ID_PATTERN = r"^CHG-[0-9]{3,}(-[a-z0-9-]+)?$"


class ScaffoldError(Exception):
    """Invalid or conflicting scaffolding request."""


def _get_framework_info(product_root: Path) -> dict[str, str]:
    from deltafuse import __version__ as running_version

    lock = product_root / ".deltafuse" / "lock.yaml"
    if lock.is_file():
        try:
            data = yaml.safe_load(lock.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("framework"), dict):
                fw = data["framework"]
                return {
                    "version": str(fw.get("version", running_version)),
                    "content_hash": str(fw.get("content_hash", "sha256:" + ("0" * 64))),
                }
        except Exception:
            pass
    return {
        "version": running_version,
        "content_hash": "sha256:" + ("0" * 64),
    }


def _change_yaml(
    change_id: str, title: str, framework_info: dict[str, str], route: str = "code", intent: str = "feature"
) -> dict[str, Any]:
    return {
        "schema_version": 3,
        "id": change_id,
        "title": title or change_id,
        "route": route,
        "intent": intent,
    }


def scaffold_change(
    product_root: Path | str,
    change_id: str,
    *,
    route: str = "code",
    title: str = "",
    intent: str = "feature",
) -> Path:
    """Create ``docs/changes/<change-id>/`` with minimal schema-valid artifacts."""
    change_id = (change_id or "").strip()
    if not _valid_change_id(change_id):
        raise ScaffoldError(
            f"Change id '{change_id}' must match CHG-<digits>[-slug], e.g. CHG-101-auth"
        )
    if route not in VALID_ROUTES:
        raise ScaffoldError(f"route must be one of {list(VALID_ROUTES)}")

    root = Path(product_root).resolve()
    change_dir = root / "docs" / "changes" / change_id
    if change_dir.exists():
        raise ScaffoldError(f"Change directory already exists: {change_dir}")
    archive = root / "docs" / "archive" / "changes"
    if archive.is_dir() and any(p.name.endswith(f"-{change_id}") for p in archive.iterdir() if p.is_dir()):
        raise ScaffoldError(f"Change id '{change_id}' was already archived")

    fw_info = _get_framework_info(root)
    data = _change_yaml(change_id, title, fw_info, route=route, intent=intent)

    # Validate scaffolded change.yaml against storage schema
    registry = ArtifactRegistry()
    val_res = registry.validate_storage_schema("change", data)
    if not val_res.valid:
        diag_msgs = [f"{d.path}: {d.message}" for d in val_res.diagnostics]
        raise ScaffoldError(f"Scaffolded change.yaml schema validation failed: {'; '.join(diag_msgs)}")

    (change_dir / "slices").mkdir(parents=True)
    (change_dir / "tasks").mkdir()
    (change_dir / "evidence").mkdir()

    from deltafuse.core.artifact_storage import atomic_create
    content_str = strict_encode_yaml(data, kind="change")
    atomic_create(change_dir / "change.yaml", content_str.encode("utf-8"))

    req_str = (
        f"---\nchange: {change_id}\n---\n\n"
        f"# {title or change_id}\n\n"
        "<!-- Raw intent. Claims stay unverified; Intake is not closed by scaffolding. -->\n"
    )
    atomic_create(change_dir / "request.md", req_str.encode("utf-8"))
    # 3.4 П10: the request is a Worker kind; the Core vouches for the empty one it scaffolds, as the
    # Writer vouches for every later write (one `write` record naming the files).
    from deltafuse.core import receipts

    receipts.append(
        change_dir, change=change_id, kind="write", by="worker",
        act={"artifact": "request", "id": "request", "operation": "create", "fields": []},
        paths={receipts.rel_to(root, change_dir / name): receipts.file_digest(change_dir / name)
               for name in ("change.yaml", "request.md")},
    )
    return change_dir



def _valid_change_id(change_id: str) -> bool:
    import re
    return re.match(CHANGE_ID_PATTERN, change_id) is not None
