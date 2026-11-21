---
name: analyze
description: Route a normalized DeltaFuse Change through product capabilities, compare bounded slices with accepted specification and Decisions, and compute typed deltas. Use iteratively until blocking Decisions converge.
---

# Analyze

Turn claims into bounded, evidence-backed deltas. This is the lifecycle's iterative Decision-convergence step.

Context limits come from `.deltafuse/config.yaml`.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Do not auto-accept Decisions or merge.

## The step's requirement

Analyze is written one requirement at a time - the one the Core names (`requirement`, `unit`, `instruction`). Do not write routing, all slices and the rest in one invocation.

- `analyzed.routing`: `routing.yaml` from `request.md` and `docs/spec/_capabilities.yaml`. Do not load spec module bodies.
- `analyzed.slices`: one `slices/<slice_id>.md` for the capability it names (`unit`). Read only the spec files it lists. Do not collapse two capabilities into one file.
- `analyzed.gap`: the human reopened a Verify `spec-gap` or `tasks-missing`; read the archived verification it names. For `spec-gap`, bound the slices so Specify can write what the gap names - add the specification file to a slice's `spec_refs` (`deltafuse artifact write --kind slice`), or route the capability that owns it and write its slice. For `tasks-missing`, route each claim it names to the slice whose task implements and tests it (`routing.yaml` and the slices' claims), or keep the claim in its slice for Decompose to give that slice a task.

The Core derives `coverage.yaml` itself when it records the gate; do not write it.

## Context

Start with what the step's `read` lists. Route before loading detailed specification.

After routing, read only the spec modules in `spec_refs` for the named capability, related Decision records, and explicitly requested diagnostic evidence. Do not load the whole spec, codebase, tests, or unrelated Changes/tasks.

## Writing artifacts

Every artifact below is written with `deltafuse artifact write --kind <kind> --change <change-dir> --input <file.json>`, or the host's `artifact_write` tool with the same fields; put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). You write fields and prose; the Core writes `id`, `change`, a slice's `claims`, the file and its `write` record. Never write these files by hand - the leash refuses them. A refused field comes back with its reason: fix that field and call again.

## Procedure

1. Assign every `CR-001`-style claim (three digits, not `CR-01`) one `primary_capability` plus optional related capabilities, and write `routing.yaml` (kind `routing`). `claims` is a map, not a list; a claim takes only these keys. When a claim changes what another capability owns - adds to its specification or its code (`code_roots` in the catalog) - route the claim to that capability as primary and list the capability that only uses it in `related_capabilities`: a related capability gets no slice, so nothing it owns would change.

   The input's fields, their valid values and what the Core already knows are the `form` the Core hands out with the requirement; fill it in and pass it to `deltafuse artifact write`.

   Routing names capabilities the catalog already holds. When the request needs one it does not, propose it before routing - do not fold the work into a neighbouring capability:
   `deltafuse capability propose <domain>.<name> --summary "one line" --spec docs/spec/<domain>/<name>.md --change <change-dir>`.
   It is added as a `draft`, routing accepts a draft, Specify writes that spec file, and the human makes it active when accepting the specification. Cite that promised spec path in the slice's `spec_refs`: while the capability is a draft the Writer accepts it even though the file does not exist yet. Never edit the catalog by hand.
2. A slice is the group of the claims routed to one primary capability, named by it (`slices/<domain>.<capability>.md`); the Core writes its claims from the routing. The Core names the next capability without a slice; write that slice only (kind `slice`, `identity` the capability), its prose in the body. Do not collapse a multi-capability Change into a single slice: each primary capability has its own.

   The input's fields, their valid values and what the Core already knows are the `form` the Core hands out with the requirement; fill it in and pass it to `deltafuse artifact write`.
3. In each slice `body`, in prose and not as extra fields: in/out of scope, dependencies, exact spec references, unchanged behavior, risks, context budget, and the classification `intent`, `delta_kind`, `requirement_delta`, `design_impact`, `risk`, `size`.
4. Compute an explicit delta projection for specification, catalog, Decisions, tasks, tests, implementation, and evidence; use `operation: none` where considered but unchanged.
5. Create proposed Decision records (kind `decision`) only for material product, architecture, integration, policy or operational choices the request leaves open. Leave `identity` out: the Core allocates `DEC-NNNN` and keeps it `proposed`; only the human accepts it. Do not raise one for a choice the request already settles.

   The input's fields, their valid values and what the Core already knows are the `form` the Core hands out with the requirement; fill it in and pass it to `deltafuse artifact write`.

   `kind`: product | architecture | integration | policy | operational.
6. Re-run only affected slices after human clarification or a terminal Decision.

If context exceeds budget, split by connected capability components and outcomes; add integration slices instead of truncating context.

## Gate

Exit only when all claims are routed, every routing primary capability has a slice, every slice has a typed delta (a reading, not a file: no command writes one - the slice, later `spec-delta.md` and each task's `requirement_delta` carry it), blocking Decisions are terminal, accepted choices are represented in deltas, and reconciliation creates no new blocking question.

Write `routing.yaml`, `slices/**` and any Decision or catalog proposal through the Writer. The Core writes `coverage.yaml`; `change.yaml` holds no index of the Change's files. `analysis.md` is optional.

Do not skip Specify, on any route. The route is change.yaml's `route`: `code` (default), `docs`, or `ops`; if the Change was scaffolded with another route, correct it in Analyze with `deltafuse artifact write --kind change` (`{"fields": {"route": "docs"}}`).
