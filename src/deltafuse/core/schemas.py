"""Schema registry and validation utilities for DeltaFuse Draft 2020-12 schemas."""

from __future__ import annotations
import datetime
from pathlib import Path
from typing import Any
import yaml
import jsonschema
from jsonschema.validators import validator_for

from deltafuse.core.assets import AssetError, resolve_assets


def format_schema_error(schema_name: str, error: jsonschema.ValidationError) -> str:
    """`[path] message`. 3.4 П10: the synonym hints went - a Worker kind's form names its keys before a write
    and the Writer's refusal after it (core/model.py); the schemas read here are the Core's kinds."""
    path_str = " -> ".join(str(p) for p in error.path) if error.path else "root"
    return f"[{path_str}] {error.message}"


def _normalize_data_for_json(data: Any) -> Any:
    """Recursively convert Python datetime/date to ISO strings for JSON schema validation."""
    if isinstance(data, (datetime.datetime, datetime.date)):
        if isinstance(data, datetime.datetime) and data.tzinfo is not None:
            return data.isoformat().replace("+00:00", "Z")
        return data.isoformat()
    if isinstance(data, dict):
        return {k: _normalize_data_for_json(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_normalize_data_for_json(v) for v in data]
    return data


_LOADED: dict[tuple, tuple[dict[str, dict[str, Any]], dict[str, Any]]] = {}


class SchemaRegistry:
    """Registry and validator for DeltaFuse JSON schemas."""

    def __init__(self, schemas_dir: Path | str | None = None):
        if schemas_dir is None:
            # DF3-005: packaged asset bundle first, source checkout fallback.
            try:
                self.schemas_dir = resolve_assets("schemas")
            except AssetError:
                self.schemas_dir = Path("process/schemas").resolve()
        else:
            self.schemas_dir = Path(schemas_dir).resolve()

        self._schemas: dict[str, dict[str, Any]] = {}
        self._validators: dict[str, Any] = {}
        self._load_all_schemas()

    def _load_all_schemas(self) -> None:
        if not self.schemas_dir.exists():
            return
        files = sorted(self.schemas_dir.glob("*.schema.yaml"))
        signature = (self.schemas_dir, tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files))
        cached = _LOADED.get(signature)
        if cached is None:
            # Parsing and meta-validating every schema took ~0.3 s, paid by each registry a
            # command built (evidence writes, decisions); one process loads a directory once.
            schemas: dict[str, dict[str, Any]] = {}
            validators: dict[str, Any] = {}
            for file in files:
                schema_key = file.name.replace(".schema.yaml", "")
                with open(file, "r", encoding="utf-8") as f:
                    schema_dict = yaml.safe_load(f)
                validator_cls = validator_for(schema_dict)
                validator_cls.check_schema(schema_dict)
                schemas[schema_key] = schema_dict
                validators[schema_key] = validator_cls(schema_dict)
            cached = _LOADED[signature] = (schemas, validators)
        self._schemas, self._validators = dict(cached[0]), dict(cached[1])

    def get_schema(self, name: str) -> dict[str, Any]:
        normalized = name.replace(".schema.yaml", "")
        if normalized not in self._schemas:
            raise KeyError(f"Schema '{name}' not found in registry. Available: {list(self._schemas.keys())}")
        return self._schemas[normalized]

    def validate(self, schema_name: str, data: Any) -> list[str]:
        """Validates data against a named schema. Returns a list of error messages (empty if valid)."""
        normalized = schema_name.replace(".schema.yaml", "")
        if normalized not in self._validators:
            raise KeyError(f"Validator for schema '{schema_name}' not found. Available: {list(self._validators.keys())}")
        validator = self._validators[normalized]
        normalized_data = _normalize_data_for_json(data)
        errors = []
        for error in validator.iter_errors(normalized_data):
            errors.append(format_schema_error(normalized, error))
        return errors
