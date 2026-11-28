"""Deterministic Change scaffolding (AW-14).

``deltafuse new --title <title>`` creates a minimal, schema-valid Change package. 3.4 П10: change.yaml holds
no index of the Change's files any more. 3.4 П6 (section 4): the Core gives the id
(`model.new_change_id`), never the Worker; it is not one another Change in the tree carries.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from deltafuse.core.artifact_codec import strict_encode_yaml
from deltafuse.core.artifact_registry import ArtifactRegistry

VALID_ROUTES = ("code", "docs", "ops")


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
    change_id: str | None = None,
    *,
    route: str = "code",
    title: str = "",
    intent: str = "feature",
) -> Path:
    """Create ``docs/changes/<change-id>/`` with minimal schema-valid artifacts. The id is the Core's
    (`model.new_change_id` from the title); *change_id* is for a test fixture that needs a known one."""
    from deltafuse.core import receipts
    from deltafuse.core.model import CHANGE_ID, new_change_id

    if route not in VALID_ROUTES:
        raise ScaffoldError(f"route must be one of {list(VALID_ROUTES)}")
    root = Path(product_root).resolve()
    # 3.4 П6: an id is taken by a Change in the tree - live or archived, by its change.yaml, not its directory name.
    taken = {cid for cid, _ in receipts.change_dirs(root)}
    if change_id is None:
        change_id = new_change_id(title, taken)
    change_id = change_id.strip()
    if CHANGE_ID.match(change_id) is None:
        raise ScaffoldError(f"Change id '{change_id}' must match CHG-<digits>[-words]")
    if change_id in taken:
        raise ScaffoldError(f"Change id '{change_id}' is taken by another Change in the tree")
    change_dir = root / "docs" / "changes" / change_id
    if change_dir.exists():
        raise ScaffoldError(f"Change directory already exists: {change_dir}")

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
    # 3.4 П4 (question 2): the same record holds the sections of the specification the Change's difference
    # is taken against - as `HEAD` commits them (core/spec_acceptance.py).
    from deltafuse.core.spec_acceptance import ANCHORS, record_anchors

    receipts.append(
        change_dir, change=change_id, kind="write", by="worker",
        act={"artifact": "request", "id": "request", "operation": "create", "fields": []},
        paths={receipts.rel_to(root, change_dir / name): receipts.file_digest(change_dir / name)
               for name in ("change.yaml", "request.md")},
        tree={ANCHORS: record_anchors(root, change_dir)},
    )
    return change_dir
