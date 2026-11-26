---
name: specify
description: Apply one analyzed DeltaFuse slice to the normative product specification, or leave it as it is when the slice's requirements stand. Use after analysis and Decision convergence, before task decomposition.
---

# Specify

Establish the normative state from which tasks may be derived.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Do not auto-accept Decisions or merge.

## The step's requirement

Specify is written one slice at a time - the slice the Core names (`requirement` `specified.slice`, `unit`): its live `docs/spec/**` files (and `_capabilities.yaml` only for an accepted catalog delta), and that slice's entries in `spec-delta.md`. Do not load other spec modules, and do not invent new requirements. Specify is a step of every Change: a slice whose requirements stand as they are (a refactoring, a dependency update, a fix of what the specification already requires) writes nothing, and the step ends. When every slice is specified, the Core checks the delta itself (`specified.delta`: fix what it names) and puts the specification in front of the human when it changed - or when it did not and a claim of kind `expectation` expects a new behaviour (the human then accepts that the requirements stand, or returns the Change to Specify); the `specified` gate is the human's verdict. With no difference and no such claim the gate needs no human - unless the human returned the Change to Specify. A returned specification is specified again, slice by slice, with the human's reason in the instruction; the same difference and prose as the human returned are refused (`specified.changed`) - change them, or raise `deltafuse issue` when there is nothing to change.

## Context

Read the named slice, its typed delta, the spec files the step lists, accepted related Decisions/catalog delta, and only those specification files. Do not read the whole spec, codebase, or unrelated Changes.

## Procedure

1. Write the slice's requirements into its spec files, each under a heading that starts with a stable id (`## REQ-01 Title`; any uppercase prefix works, `## US-001 ...`). The Core computes what the Change adds, modifies and removes from those sections itself - nothing is listed by hand - and shows the difference to the human. Stay inside this slice's `spec_refs` files: a section changed elsewhere is refused at `specified.delta`.

   Then write this slice's prose in `spec-delta.md` - what the changed requirements now say and why - with `deltafuse artifact write --kind spec-delta --change <change-dir> --input <file.json>` (or the host's `artifact_write` tool), the slice's capability as `identity`; put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). Each slice has its own section; writing it again replaces only that section. Never write this file by hand: the leash refuses it. The input, the difference so far and the slice's anchors are the `form` the Core hands out with the requirement; a refusal comes back as the same form with its errors.
2. Edit only declared specification files and requirements. Keep the live spec imperative and free of change-log prose.
3. Apply an accepted capability catalog delta when required.
4. Mirror every accepted Decision that affects observable behavior, a contract, policy, or required invariant into the named spec files.
5. If the slice's requirements stand, do not edit the specification and write no prose: the step ends with nothing written. Each task names the requirement it keeps in its own `spec_refs`.
6. The human reviews the normative edits once all slices are specified; their verdict is recorded by the Core, never in `spec-delta.md`.

Do not implement code. A newly discovered material question: stop; do not continue Specify.

## Gate

The human accepted the specification change; or the specification is unchanged - the Core's difference is empty - and either no claim expects a new behaviour or the human accepted that the requirements stand. No normative behavior remains only in a request, Decision, design, or task.

Do not write deploy YAML or `docs/ops/**`; those belong to `route: ops` Implement.

Write requirements with RFC 2119 `MUST` / `SHALL` (or `ДОЛЖЕН`). Prefer EARS: WHEN [condition] THE SYSTEM SHALL [observable behavior]. EARS is style, not a new artifact and not a substitute for live `docs/spec/**`.
