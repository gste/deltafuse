---
name: specify
description: Apply one analyzed DeltaFuse slice to the normative product specification, or prove the accepted specification is unchanged. Use after analysis and Decision convergence, before task decomposition.
---

# Specify

Establish the normative state from which tasks may be derived.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Do not auto-accept Decisions or merge.

## The step's requirement

Specify is written one slice at a time - the slice the Core names (`requirement` `specified.slice`, `unit`): its live `docs/spec/**` files (and `_capabilities.yaml` only for an accepted catalog delta), and that slice's entries in `spec-delta.md`. Do not load other spec modules, and do not invent new requirements. When every slice is specified, the Core checks the delta itself (`specified.delta`: fix what it names) and puts the specification in front of the human; the `specified` gate is the human's verdict. A rejected specification is specified again, slice by slice.

## Context

Read the named slice, its typed delta, the spec files the step lists, accepted related Decisions/catalog delta, and only those specification files. Do not read the whole spec, codebase, or unrelated Changes.

## Procedure

1. If `requirement_delta` changes requirements, record this slice in `spec-delta.md` with `deltafuse artifact write --kind spec-delta --change <change-dir> --input <file.json>` (or the host's `artifact_write` tool with the same fields); put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). The Core writes `change` and the file itself. Never write this file by hand: the leash refuses it. A refused field comes back with its reason - fix that field and call again. Name only this slice's entries - every list present even when empty, each entry a spec path with the requirement anchor - the id a heading of that spec file starts with (`## REQ-01 Title` is cited as `#REQ-01`; any uppercase prefix works, `## US-001 ...` as `#US-001`, never a slug of the heading text); the Core merges them with earlier slices and appends your prose:

   ```json
   {
     "identity": "spec-delta",
     "fields": {
       "slices": ["SLICE-01"],
       "added": ["docs/spec/<domain>/<capability>.md#REQ-ID"],
       "modified": [],
       "removed": []
     },
     "body": "## SLICE-01\n\nWhat changes for the human reviewer, in prose."
   }
   ```

   Use stable requirement/scenario IDs. Added/modified paths must stay inside this slice's `spec_refs`.
2. Edit only declared specification files and requirements. Keep the live spec imperative and free of change-log prose.
3. Apply an accepted capability catalog delta when required.
4. Mirror every accepted Decision that affects observable behavior, a contract, policy, or required invariant into the named spec files.
5. If `requirement_delta: none`, do not edit spec; record exact accepted `spec_refs` proving sufficiency.
6. The human reviews the normative edits once all slices are specified; their verdict is recorded by the Core, never in `spec-delta.md`.

Do not implement code. A newly discovered material question: stop; do not continue Specify.

## Gate

The human accepted the specification change, or the specification is proven unchanged by exact references. No normative behavior remains only in a request, Decision, design, or task.

Do not write deploy YAML or `docs/ops/**`; those belong to `route: ops` Implement.

Write requirements with RFC 2119 `MUST` / `SHALL` (or `ДОЛЖЕН`). Prefer EARS: WHEN [condition] THE SYSTEM SHALL [observable behavior]. EARS is style, not a new artifact and not a substitute for live `docs/spec/**`.
