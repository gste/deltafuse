"""Deterministic YAML and frontmatter codec for DeltaFuse artifacts (AW-04).

Defines stable key ordering, strict scalar quoting, literal multiline formatting,
pre-serialization round-trip equality validation, and metadata canonicalization opt-in.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any
import yaml

from deltafuse.core.artifact_reader import strict_parse_yaml, strict_read_artifact, ArtifactReaderError


class ArtifactCodecError(Exception):
    """Raised when artifact encoding, round-trip validation, or formatting opt-in fails."""

    def __init__(self, message: str, *, code: str = "codec_error", preview_hash: str | None = None, hint: str | None = None):
        full_msg = f"[{code}] {message}"
        super().__init__(full_msg)
        self.message = message
        self.code = code
        self.preview_hash = preview_hash
        self.hint = hint


# The Core's own kinds; a Worker kind's order is its fields' order in core/model.py (3.4 П10).
STANDARD_KEY_ORDERS: dict[str, list[str]] = {
    "evidence": [
        "schema_version",
        "change",
        "task",
        "phase",
        "timestamp",
        "command",
        "exit_code",
        "result",
        "red",
        "summary",
        "changed_paths",
        "spec_status",
        "base_revision",
        "recorded_by",
        "recorded_sha256",
    ],
    "coverage": ["change", "claims"],
    "capability": ["schema_version", "domains", "policies"],
    "lock": ["schema_version", "framework"],
}

_RESERVED_STRINGS = {
    "yes", "no", "y", "n", "true", "false", "on", "off",
    "null", "~", "none", ".nan", ".inf", "-.inf", "+.inf", ".nan", ".inf"
}
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class StrictYamlDumper(yaml.SafeDumper):
    """PyYAML SafeDumper enforcing deterministic scalar quoting and multiline style."""

    def represent_str(self, data: str) -> yaml.Node:
        lowered = data.lower()
        if (
            lowered in _RESERVED_STRINGS
            or _DATE_PATTERN.match(data)
            or (data.startswith("0") and len(data) > 1 and data.isdigit())
            or data.isdigit()
        ):
            return self.represent_scalar("tag:yaml.org,2002:str", data, style='"')
        if "\n" in data:
            return self.represent_scalar("tag:yaml.org,2002:str", data, style="|")
        return super().represent_str(data)


StrictYamlDumper.add_representer(str, StrictYamlDumper.represent_str)


def order_dict_keys(data: dict[str, Any], kind: str) -> dict[str, Any]:
    """Order mapping keys according to the kind's standard key order, followed by extension keys."""
    from deltafuse.core.model import KINDS

    order = [f.name for f in KINDS[kind].fields] if kind in KINDS else STANDARD_KEY_ORDERS.get(kind, [])
    ordered: dict[str, Any] = {}
    
    # First add standard keys in defined order if present in data
    for k in order:
        if k in data:
            ordered[k] = data[k]

    # Next add any remaining keys alphabetically
    for k in sorted(data.keys()):
        if k not in ordered:
            ordered[k] = data[k]

    return ordered


def strict_encode_yaml(data: dict[str, Any], kind: str = "task") -> str:
    """Encode a Python dictionary to canonical YAML string with pre-serialization roundtrip validation."""
    if not isinstance(data, dict):
        raise ArtifactCodecError("Metadata payload must be a mapping/dict")

    ordered_data = order_dict_keys(data, kind)

    try:
        dumped = yaml.dump(
            ordered_data,
            Dumper=StrictYamlDumper,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )
        if not dumped.endswith("\n"):
            dumped += "\n"
    except Exception as ex:
        raise ArtifactCodecError(f"YAML dump failed: {ex}") from ex

    # Pre-serialization round-trip equality check
    try:
        parsed = strict_parse_yaml(dumped)
    except ArtifactReaderError as ex:
        raise ArtifactCodecError(f"Pre-serialization round-trip parse failed: {ex}") from ex

    if parsed != ordered_data:
        raise ArtifactCodecError(
            "Pre-serialization round-trip equality check failed; emitted YAML changed semantic data values",
            code="roundtrip_mismatch",
        )

    return dumped


