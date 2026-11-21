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

1. Write the slice's requirements into its spec files, each under a heading that starts with a stable id (`## REQ-01 Title`; any uppercase prefix works, `## US-001 ...`). The Core computes what the Change adds, modifies and removes from those sections itself - nothing is listed by hand - and shows the difference to the human. Stay inside this slice's `spec_refs` files: a section changed elsewhere is refused at `specified.delta`.

   Then write this slice's prose in `spec-delta.md` - what the changed requirements now say and why - with `deltafuse artifact write --kind spec-delta --change <change-dir> --input <file.json>` (or the host's `artifact_write` tool), the slice's capability as `identity`; put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). Each slice has its own section; writing it again replaces only that section. Never write this file by hand: the leash refuses it. The input, the difference so far and the slice's anchors are the `form` the Core hands out with the requirement; a refusal comes back as the same form with its errors.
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
