"""The product's pin: `.deltafuse/lock.yaml` names the Core a product is run by, and nothing else (3.4 П11)."""

from __future__ import annotations
from typing import Any

LEASH_MODES = frozenset({"off", "advisory", "enforce"})
LOCK_SCHEMA_VERSION = 3


def lock_schema_version_errors(lock: dict[str, Any] | None) -> list[str]:
    """Fail-closed check that the lock pin uses a supported lock contract."""
    data = lock if isinstance(lock, dict) else {}
    version = data.get("schema_version")
    if version == LOCK_SCHEMA_VERSION:
        return []
    return [
        f"Unsupported lock schema_version {version!r}; this Core supports lock "
        f"schema_version {LOCK_SCHEMA_VERSION} only — re-run the installer"
    ]


def normalize_leash_mode(value: Any) -> str | None:
    """Return a valid leash mode or None if missing/invalid.

    Unquoted YAML 1.1 `off` loads as boolean False; treat that as `off`.
    """
    if value is None or value == "":
        return None
    if value is False:
        return "off"
    if isinstance(value, bool):
        return None
    mode = str(value).strip().lower()
    if mode in LEASH_MODES:
        return mode
    return None


def format_lock_yaml(
    *,
    version: str,
    source: str,
    content_hash: str,
) -> str:
    """Canonical lock.yaml text written by the installer: the pin only."""
    hash_value = content_hash if content_hash.startswith("sha256:") else f"sha256:{content_hash}"
    return (
        f"schema_version: {LOCK_SCHEMA_VERSION}\n"
        f"framework:\n"
        f"  version: {version}\n"
        f"  source: {source}\n"
        f"  content_hash: {hash_value}\n"
    )


def product_pin_errors(product_root: Any) -> list[str]:
    """Why this Core may not judge or move the product: it is not the Core the lock pins, or the
    config asks for another framework than the lock holds (audit 2026-11-17, FW-10, FL-11).

    A Core whose identity differs from the pin was refused by `artifact write` alone; the
    pre-commit hook and `deltafuse leash` judged the product by another Core's rules. The one check
    (3.4 П11): the gates (`open.pin`, `open.legacy`), `next`, `done`, `evidence`, `new`, the Artifact
    Writer, `validate-layout`, `check`, the hook and `deltafuse leash`. A directory with no lock is not judged.
    """
    from pathlib import Path

    import yaml

    root = Path(product_root)
    lock_file = root / ".deltafuse" / "lock.yaml"
    if not lock_file.is_file():
        return []
    from deltafuse.core.artifact_registry import ArtifactRegistry, ArtifactRegistryError
    from deltafuse.core.assets import AssetError

    way_out = (
        "run the Core this product pins, or upgrade the product - close its active Changes "
        "(`deltafuse decide <change-dir> --close --status rejected|superseded --note \"<why>\"`), then "
        "`deltafuse init <product-root> --force`"
    )
    errors: list[str] = []
    from deltafuse.core.receipts import legacy_refusal

    legacy = legacy_refusal(root)
    if legacy:
        errors.append(legacy)
    try:
        ArtifactRegistry(root).verify_product_lock(root)
    except (ArtifactRegistryError, AssetError) as ex:
        errors.append(f"{ex}: {way_out}")

    def load(path: Path) -> dict[str, Any]:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            return {}
        return data if isinstance(data, dict) else {}

    config, lock = load(root / ".deltafuse" / "config.yaml"), load(lock_file)
    wanted = config.get("framework") if isinstance(config.get("framework"), dict) else {}
    pinned = lock.get("framework") if isinstance(lock.get("framework"), dict) else {}
    fix = "set .deltafuse/config.yaml back to what the lock holds, or upgrade the product as above"
    if wanted.get("version") and pinned.get("version") and wanted["version"] != pinned["version"]:
        errors.append(
            f"config asks for framework version {wanted['version']}, the lock pins {pinned['version']}: {fix}"
        )
    source = wanted.get("source")
    if source and pinned.get("source"):
        asked = f"deltafuse://v{wanted.get('version')}" if source == "deltafuse" else source
        if asked != pinned["source"]:
            errors.append(f"config asks for framework source '{source}', the lock pins '{pinned['source']}': {fix}")
    return errors
