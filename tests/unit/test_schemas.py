from deltafuse.core.schemas import SchemaRegistry

ALL_SCHEMAS = [
    "capability",
    "change",
    "coverage",
    "decision",
    "evidence",
    "routing",
    "slice",
    "spec-delta",
    "task",
]

def test_all_expected_schemas_loaded(registry: SchemaRegistry):
    for schema_name in ALL_SCHEMAS:
        schema = registry.get_schema(schema_name)
        assert schema is not None
        assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
        assert f"https://deltafuse.dev/schemas/v3/{schema_name}.schema.yaml" in schema.get("$id", "")


def test_coverage_schema_validation(registry: SchemaRegistry):
    valid_coverage = {
        "change": "CHG-001",
        "claims": {
            "CR-001": {
                "slice": "system.core",
                "tasks": ["TASK-001"],
                "spec_refs": ["docs/spec/auth.md#REQ-01"],
                "evidence": {
                    "red": "evidence/red/TASK-001.yaml",
                    "green": "evidence/green/TASK-001.yaml",
                },
            }
        }
    }
    assert registry.validate("coverage", valid_coverage) == []
    # 3.4 П10: a claim has no status (its state is folded from the records); the claim object is strict.
    with_status = {"change": "CHG-001", "claims": {"CR-001": dict(valid_coverage["claims"]["CR-001"],
                                                                  status="implemented")}}
    assert registry.validate("coverage", with_status) != []

    with_schema_version = dict(valid_coverage, schema_version=3)
    assert registry.validate("coverage", with_schema_version) == []
    with_unknown = dict(valid_coverage, unexpected_key="ok")
    assert registry.validate("coverage", with_unknown) == []

def test_evidence_schema_validation(registry: SchemaRegistry):
    """Schema 4 (3.4 П3): what the Core's own run of the tests says."""
    valid_evidence = {
        "schema_version": 4,
        "change": "CHG-001",
        "task": "TASK-001",
        "phase": "red",
        "timestamp": "2026-09-04T12:00:00Z",
        "command": "python -m pytest tests/test_auth.py",
        "exit_code": 1,
        "result": "expected-failure",
        "red": "authentic",
        "summary": "Test failed with AssertionError as expected",
        "changed_paths": ["tests/test_auth.py"],
        "spec_status": "unchanged",
        "tests": {"source": "pytest", "failed": ["tests.test_auth::test_x"],
                  "cases": [{"id": "tests.test_auth::test_x", "red": "assertion"}]},
    }
    assert registry.validate("evidence", valid_evidence) == []
    assert registry.validate("evidence", {**valid_evidence, "failure_category": "behavioral-mismatch"})
    assert registry.validate("evidence", {**valid_evidence, "schema_version": 3})

    already_green = dict(valid_evidence)
    already_green["exit_code"] = 0
    already_green["result"] = "already-green"
    already_green["red"] = "already-green"
    already_green["summary"] = "Public oracle already passes"
    assert registry.validate("evidence", already_green) == []

    # A suite run takes no task and needs its tree's revision
    valid_suite = {
        "schema_version": 4,
        "change": "CHG-001",
        "task": None,
        "phase": "suite",
        "timestamp": "2026-09-04T12:00:00Z",
        "command": "python -m pytest",
        "exit_code": 0,
        "result": "passed",
        "role": "baseline",
        "summary": "Suite passed",
        "spec_status": "unchanged",
        "expected": [],
        "unexpected": [],
        "base_revision": "sha256:" + ("0" * 64),
    }
    assert registry.validate("evidence", valid_suite) == []

    missing_revision = dict(valid_suite)
    del missing_revision["base_revision"]
    assert len(registry.validate("evidence", missing_revision)) > 0
    assert registry.validate("evidence", {**valid_suite, "phase": "regression", "task": "TASK-001"})


def test_capability_schema_validation(registry: SchemaRegistry):
    valid_catalog = {
        "schema_version": 3,
        "domains": {
            "identity": {
                "summary": "User authentication and authorization",
                "responsibility": "Manages credentials and security tokens",
                "capabilities": {
                    "auth": {
                        "summary": "Primary token validation",
                        "responsibility": "Handles login",
                        "type": "business",
                        "status": "active",
                        "excludes": ["Billing"],
                        "actors": ["user"],
                        "entities": ["token"],
                        "events": ["login-attempt"],
                        "spec": ["docs/spec/auth.md"],
                        "policies": ["policy.security"],
                        "code_roots": ["src/auth"],
                        "test_roots": ["tests/auth"],
                        "depends_on": []
                    }
                }
            }
        },
        "policies": {
            "policy.security": {
                "summary": "Security baseline",
                "spec": ["docs/spec/policies/security.md"],
                "applies_to": ["identity.*"]
            }
        }
    }
    assert registry.validate("capability", valid_catalog) == []


STANDALONE_VERSIONED = ["change", "evidence", "capability"]
CHANGE_NESTED = ["task", "slice", "decision", "spec-delta", "routing", "coverage"]


def test_schema_id_version_matches_declared_schema_version():
    """V3-FIX-012 / V3-FIX-013: the $id major version and the artifact
    versioning model must agree for every canonical schema."""
    from deltafuse.core.schemas import SchemaRegistry

    registry = SchemaRegistry()
    for name in ALL_SCHEMAS:
        schema = registry.get_schema(name)
        assert "/schemas/v3/" in schema["$id"], name
        if name in STANDALONE_VERSIONED:
            assert schema.get("required") and "schema_version" in schema["required"], name
            version = schema["properties"]["schema_version"]
            if name == "evidence":
                # 3.4 П3: an evidence record the Core runs itself is schema 4 (`red`, `tests.cases`, suite).
                assert 4 in (version.get("enum") or [version.get("const")]), name
            else:
                assert version["const"] == 3, name
        else:
            assert "schema_version" not in schema.get("required", []), name
            assert "V3-FIX-013" in schema.get("description", ""), name
