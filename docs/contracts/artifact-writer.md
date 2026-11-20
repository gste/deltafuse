# Artifact Writer Contract v1

**Contract Version:** 1  
**Target Storage Schemas:** v3  
**Framework Version:** 3.3.9 (this document describes it)  
**Schema URI:** `https://deltafuse.dev/contracts/artifact-writer/v1`  
**Receipt Schema URI:** `https://deltafuse.dev/contracts/artifact-writer/receipt/v1`  

## 1. Overview

The Artifact Writer contract defines the typed operation transport envelope, operation descriptors, receipt structure, patch protocol, and error diagnostics for the DeltaFuse Core serialization service.

It acts as a serialization and persistence protocol between callers (Workers, host wrappers, CLI) and DeltaFuse Core storage. It does **not** grant authorization to mutate Core-owned fields or execute lifecycle transitions.

The Worker's command is `deltafuse artifact write --kind <kind> --change <change-dir> --input <json|->`: it names the artifact (`identity` or `target`), and the Core decides whether that is a `create` or an `update` and keeps the `change.yaml` child index itself. The `describe`, `validate` and `update-index` operations and the `artifact create|update|describe|validate|update-index` subcommands were removed in 3.3.9; the service keeps `create` and `update`.

---

## 2. Operation Envelopes

All operation requests pass a closed JSON/YAML request envelope validating against `docs/contracts/artifact-writer.schema.yaml`:

```yaml
request_id: "req-001"
operation: "create" # create | update
kind: "task"        # task | slice | spec-delta | routing | change | ...
change: "CHG-001"
identity: "TASK-001"
semantic_payload:
  title: "Add authentication handler"
  kind: "feature"
  allowed_paths: ["src/auth.py"]
```

### Fields:
- `request_id`: Required string identifier for transaction tracking and idempotency.
- `operation`: Required enum (`create`, `update`). `deltafuse artifact write` sets it; the Worker does not.
- `kind`: Required enum corresponding to one of the 10 storage schemas.
- `change`: Owning Change ID or relative directory path.
- `identity`: Specific artifact identifier (e.g. `TASK-001`); required for `create`.
- `target`: Relative file path (e.g. `tasks/TASK-001.md`) for `update`.
- `expected_sha256`: Optional SHA256 digest of target file before update (concurrency control).
- `semantic_payload`: Object containing initial semantic fields on `create`.
- `patch`: Object containing JSON Pointer edits on `update`.
- `body`: Optional opaque markdown body content.

---

## 3. Patch Semantics

Updates use an explicit JSON Pointer patch language (`patch` property):

```yaml
patch:
  set:
    - path: "/title"
      value: "Updated Auth Title"
  remove:
    - "/design_ref"
  canonicalize_metadata: false
```

### Rules:
- `set`: List of `{path, value}` objects. `path` MUST be a valid JSON Pointer starting with `/`.
- `remove`: List of JSON Pointer strings starting with `/`. Cannot remove schema-required fields.
- `canonicalize_metadata`: Boolean opt-in authorizing frontmatter re-ordering/re-formatting if raw frontmatter differs from canonical codec output.
- Pointer targets MUST match updatable semantic fields defined in the target kind's descriptor. Core-owned fields (e.g. `/status`) are rejected.

---

## 4. Per-Kind Operation Descriptors

Operation descriptors reside in `process/artifact-operations/*.descriptor.yaml` and are indexed by `process/artifact-operations/manifest.json`.

| Kind | Allowed Operations | Public Semantic Fields | Core-Owned Fields |
|---|---|---|---|
| `task` | `create`, `update` | `title`, `kind`, `depends_on`, `requirement_delta`, `spec_refs`, `design_ref`, `allowed_paths`, `forbidden_paths`, `context_budget` | `id`, `change`, `slice`, `status` |
| `slice` | `create`, `update` | `title`, `primary_capability`, `related_capabilities`, `policies`, `spec_refs`, `claims`, `depends_on`, `context_budget` | `id`, `change`, `status` |
| `spec-delta` | `create`, `update` | `slices`, `added`, `modified`, `removed` | `change`, `status` |
| `routing` | `create`, `update` | `route`, `claims` | `change` |
| `change` | `update` | `title`, `intent`, `risk`, `source/request`, `source/intake_refs`, `analysis/summary`, `route` | `schema_version`, `id`, `status`, `framework`, `analysis/routing`, `deltas`, `slices`, `decisions`, `tasks`, `verification` |
| `decision` | `create`, `update` (only while `proposed`) | `title`, `kind`, `owner`, `date`, `affects`, `supersedes`, `superseded_by` | `id`, `change`, `status` |
| `evidence` | None (`deltafuse evidence` writes it) | None | All fields (kernel stamped) |
| `coverage` | None (the Core writes it when `done` records a gate) | None | `change`, `claims` |
| `capability` | None | None | `schema_version`, `domains`, `policies` |
| `lock` | None | None | `schema_version`, `framework` |

Rules that hold for every operation:

- **A kind writes its own file.** `task`: `tasks/TASK-*.md`; `slice`: `slices/SLICE-*.md`; `spec-delta`: `spec-delta.md`; `routing`: `routing.yaml`; `change`: `change.yaml` (all inside the Change); `decision`: `docs/decisions/DEC-*.md`. Any other `target` is refused (`kind_target_mismatch`): `--kind routing` cannot write `coverage.yaml`.
- **An identity has one file.** Creating an identity that already has a file (the target, or `<ID>-<slug>.md` beside it) is refused with `already_exists` before a transaction is opened.
- **A task's title** is the heading of its body (`# TASK-001: <title>`); `set /title` rewrites that heading.
- **A task's paths.** `allowed_paths` and `forbidden_paths` are plain product paths: relative to the product root, `/`, no `..`, `.` or empty segment. They, and the set of tasks, are fixed when Decompose closes: once the Change's receipts are past the `decomposed` gate the Writer refuses a new task and any change of these two fields, also for a task still `pending`.

---

## 5. Durable Receipts

Every mutating operation returns a receipt conforming to `process/artifact-operations/receipt.schema.yaml` (the receipt is returned, not stored: what the Writer wrote is one `write` record in the journal of its Change, `docs/changes/<dir>/receipts.jsonl`, with no absolute path; the write-ahead log `.deltafuse/journal/` stays local):

- `request_id`, `transaction_id`, `timestamp`
- `operation`, `kind`, `target`
- `operation_schema` (version and hash)
- `storage_schema` (kind, version=3, id, hash)
- `serializer_revision` (integer)
- `request_sha256`, `payload_sha256`, `previous_sha256`, `result_sha256`
- `changed` (boolean flag)
- `outcome` (`prepared`, `published`, `committed`, `recovered`, `failed`)
- `authority` (`actor`, `work_item`, `product_root`)
- `validation_scopes` (schema, policy, reference validation statuses)
- `receipt_sha256` (digest of receipt excluding self)

---

## 6. Exit Codes and Diagnostic Errors

Proposed CLI exit codes:
- `0`: Success.
- `2`: Invalid input, envelope, or schema validation failure.
- `3`: Authorization or Core-owned field write denied.
- `4`: Target SHA256 mismatch or concurrency lock failure.
- `5`: Persistence error or indeterminate transaction state.

An unavailable or corrupt installed Writer contract returns exit `5` with
`asset_resolution_failed` (stage `schema`, path `/`, message at most 512
characters). It performs no mutation and never falls back to a contract in the
caller's working directory. Reinstall a verified bundle, or regenerate the
bundle with `scripts/sync_assets.py` when developing from source.
