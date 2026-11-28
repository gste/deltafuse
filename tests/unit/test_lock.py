from deltafuse.core.lock import (
    LOCK_SCHEMA_VERSION,
    format_lock_yaml,
    lock_schema_version_errors,
    normalize_leash_mode,
)


def test_yaml11_off_boolean_is_the_off_mode():
    assert normalize_leash_mode(False) == "off"
    assert normalize_leash_mode("banana") is None


def test_format_lock_yaml_is_the_pin_only():
    text = format_lock_yaml(version="2.0.0", source="deltafuse://v2.0.0", content_hash="abc")
    assert "workflow" not in text  # 3.4 П11: `auto_accept_decisions` was read by nothing
    assert "content_hash: sha256:abc" in text
    assert f"schema_version: {LOCK_SCHEMA_VERSION}\n" in text


def test_lock_schema_version_errors_fail_closed():
    assert lock_schema_version_errors({"schema_version": 3}) == []
    assert lock_schema_version_errors({"schema_version": 2})
    assert lock_schema_version_errors({})
    assert lock_schema_version_errors(None)


def test_lock_pin_validates_against_lock_contract_v3():
    import yaml

    from deltafuse.core.schemas import SchemaRegistry

    registry = SchemaRegistry()
    lock = yaml.safe_load(
        format_lock_yaml(
            version="9.9.9",
            source="deltafuse://v9.9.9",
            content_hash="sha256:" + "0" * 64,
        )
    )
    assert registry.validate("lock", lock) == []
    assert registry.validate("lock", {**lock, "schema_version": 2})
    assert registry.validate("lock", {**lock, "framework": {**lock["framework"], "content_hash": "sha256:short"}})
    assert registry.validate("lock", {**lock, "workflow": {"auto_accept_decisions": False}})
