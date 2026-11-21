# Artifact Writer Contract v2

**Contract Version:** 2 (DeltaFuse 3.4, project П10)
**Target Storage Schemas:** v3, generated from `src/deltafuse/core/model.py`

## 1. Overview

The Artifact Writer is the Worker's one way to write a structural artifact of a Change: one file, then
one `write` record in the Change's journal `docs/changes/<dir>/receipts.jsonl`. Every kind the Worker
writes is defined once, in `src/deltafuse/core/model.py`: the place of its file, who gives its id, the
gate until which it is written, and its fields (type, owner, instruction). The kind's schema in
`process/schemas/`, the Writer's checks, its refusal and the form `deltafuse next --json` hands out are
built from that definition.

```
deltafuse artifact write --kind <kind> --change <change-dir> --input <file.json | -> [--json]
```

The Writer does not authorise lifecycle moves: `deltafuse done` records gates, `deltafuse decide` the
human's verdicts. The Core's own kinds (evidence, coverage, the capability catalogue, the lock) are
written by Core commands, never through the Writer.

## 2. The input

```json
{"identity": "TASK-002", "fields": {"title": "Charge the fee", "allowed_paths": ["src/fee.py"]}, "body": "Prose."}
```

- `identity` - only where the Worker names the artifact: a task (`TASK-NNN`; left out, the Core gives
  the next number), a slice (its capability, `billing.fees`), a section of `spec-delta.md` (the slice's
  capability: the write replaces that section of prose alone), a Decision to edit (`DEC-NNNN`; left out,
  the next number). Another kind that is one file (`change`, `request`, `routing`) takes none.
- `fields` - the kind's fields the Worker writes. A field sent replaces the one on disk; a field left
  out stays as it is.
- `body` - the prose of a kind with a body; left out, the prose on disk stays.

The Worker never names a path: `target` is refused, and so is `request_id` (there is none).

## 3. What one write does

1. Takes the product's mutation lock and folds the Change's journal: a damaged journal, or a closed or
   archived Change, stops the write (exit 2).
2. Finds the kind and the place of its file in the model.
3. Reads the file as it is. Its bytes must be the ones the last record naming the path vouches for;
   otherwise the file was edited by hand and only a whole write (every field of the kind) is taken.
4. Lays the fields sent over the file, and checks the Change with the new content in place: the step
   that owns the kind is still open (its `until` gate is not recorded, or a verdict voided it), the
   kind's schema, and every reference into the rest of the Change - claims of the request, capabilities
   of the catalogue, slices, tasks (no dependency cycle), specification files.
5. Serialises the kind in the model's order and replaces the file atomically. Bytes equal to the file's,
   with a record vouching for them, are a no-op: nothing is written and no record appended.
6. Appends one record to `receipts.jsonl`:

```json
{"kind": "write", "by": "worker", "act": {"artifact": "task", "id": "TASK-002", "operation": "create",
 "fields": ["allowed_paths", "title"]}, "paths": {"docs/changes/CHG-001/tasks/TASK-002.md": "<sha256>"}}
```

`deltafuse next --json` hands out the input of the kind a requirement writes as its `form`: what the Core
knows filled in, the rest a placeholder, the valid values in `choices`, the field instructions in
`fields`, and for Decompose and Specify the Change's computed difference to the specification. A refusal
(exit 1) prints the same form with `errors` by field path.

The gates no longer read a Worker kind's schema: `open.package` asks only that each file's bytes are the
ones its last record vouches for (or a human's allowance names); a hand-written file is named as such.

A write cut between the file and its record is finished by running the same write again: the bytes are
already there, so only the record is appended. There is no transaction journal, no request id and no
recovery (the local `.deltafuse/journal/` of earlier versions is removed by `deltafuse init --force`).

## 4. Kinds and fields

The kinds, their places and the fields the Worker writes are the model's; the table is generated from it
(tests/unit/test_model_schemas.py, `DELTAFUSE_UPDATE_DOCS=1`).

<!-- generated: kinds -->
| kind | file | written until | Worker fields | Core fields |
|---|---|---|---|---|
| `change` | `change.yaml` | `analyzed` | `title`, `intent` (until `intake`), `route` | `schema_version`, `id` |
| `request` | `request.md` | `intake` | `sources`, `claims`, `claims.kind`, `claims.text`, body | `change` |
| `routing` | `routing.yaml` | `analyzed` | `claims`, `claims.primary_capability`, `claims.related_capabilities` | `change` |
| `slice` | `slices/{id}.md` | `analyzed` | `spec_refs`, body | `id`, `change`, `claims` |
| `spec-delta` | `spec-delta.md` | `specified` | body | `change` |
| `task` | `tasks/{id}.md` | `decomposed` | `slice`, `title`, `depends_on`, `requirement_delta`, `spec_refs`, `allowed_paths`, body | `id`, `change` |
| `decision` | `docs/decisions/{id}.md` | while proposed | `title`, body | `id`, `status`, `change` |
<!-- /generated -->

## 5. The refusal

A refused write changes nothing and exits 1. With `--json` it prints `{"ok": false, "form": {...}}`: the
kind's form - the input with what the Core knows filled in, the valid values (`choices`), each field's
instruction - and `errors`, one per field path:

```json
{"path": "/claims/CR-009", "message": "'CR-009' is not a claim of request.md; valid: CR-001, CR-002"}
```

## 6. Exit codes

- `0` - written, or a no-op.
- `1` - refused: the form with the errors.
- `2` - the write cannot run: no product or Change, the product's pin does not hold, the input is not
  JSON, the journal is damaged, the Change is closed.
