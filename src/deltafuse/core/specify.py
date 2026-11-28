"""Specify: the specification files a slice may write."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from deltafuse.core.analyze import catalog_spec_refs, load_slice_records

_CATALOG_FILE = "docs/spec/_capabilities.yaml"

_SLICE_READ = [
    "docs/changes/*/request.md",
    "docs/changes/*/routing.yaml",
    "docs/changes/*/change.yaml",
    "docs/changes/*/slices/**",
    "docs/changes/*/spec-delta.md",
    "docs/decisions/**",
]
_SLICE_WRITE = [
    "docs/changes/*/spec-delta.md",
    "docs/changes/*/change.yaml",
    "docs/changes/*/slices/**",
    _CATALOG_FILE,
]
_CLOSE_READ = [
    "docs/changes/*/change.yaml",
    "docs/changes/*/slices/**",
    "docs/changes/*/spec-delta.md",
]
_CLOSE_WRITE = [
    "docs/changes/*/change.yaml",
    "docs/changes/*/spec-delta.md",
]


def spec_ref_file(ref: str) -> str:
    return ref.split("#", 1)[0].strip().replace("\\", "/")


def _unique_files(refs: list[str]) -> list[str]:
    files: list[str] = []
    for ref in refs:
        path = spec_ref_file(ref)
        if path and path not in files:
            files.append(path)
    return files


def slice_spec_refs(record: Any, product_root: Path | str) -> list[str]:
    refs = list(record.spec_refs)
    if not refs:
        refs = list(catalog_spec_refs(product_root, record.primary_capability))
    return refs


def allowed_live_spec_files(change_path: Path | str, product_root: Path | str) -> set[str]:
    allowed = {_CATALOG_FILE}
    for record in load_slice_records(change_path):
        for path in _unique_files(slice_spec_refs(record, product_root)):
            allowed.add(path)
    return allowed
