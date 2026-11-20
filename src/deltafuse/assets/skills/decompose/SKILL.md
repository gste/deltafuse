---
name: decompose
description: Decompose one specified DeltaFuse slice into dependency-ordered atomic task files inside its Change package. Use after the specification gate; do not use to discover requirements.
---

# Decompose

Create executable work without creating new product law.

Context limits come from `.deltafuse/config.yaml`.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not auto-accept Decisions or merge.

Decompose is an open step: only you know when the last task is written. Say the step is done only when every requirement of the accepted specification has its task - Decompose closes then, and the tasks' paths are fixed from that moment.

## Context

Read one specified slice and typed delta, exact accepted spec references, optional `design.md`, capability dependencies, compact code/test index or narrowly selected files, and existing task IDs/dependencies.

Do not read all raw intake, the entire spec/codebase, or unrelated Changes/tasks.

## Procedure

1. Create each task with the Artifact Writer, one call per task: `deltafuse artifact write --kind task --change <change-dir> --input <file.json>` (or the host's `artifact_write` tool with the same fields); put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). The Core writes `id`, `change`, `context_budget` and the file itself. Never write this file by hand: the leash refuses it. A refused field comes back with its reason - fix that field and call again. The Core also adds the task to `change.yaml`.
2. Give each task one verifiable outcome that fits one implementation context. The input, with ids `TASK-001`, `TASK-002`, … (digits only):

   ```json
   {
     "identity": "TASK-001",
     "fields": {
       "slice": "SLICE-01",
       "title": "One line of the outcome",
       "kind": "feature",
       "depends_on": [],
       "requirement_delta": "added",
       "spec_refs": ["docs/spec/<domain>/<capability>.md#REQ-ID"],
       "design_ref": null,
       "allowed_paths": ["src/<module>.py", "tests/test_<module>.py"],
       "forbidden_paths": []
     },
     "body": "The outcome, the test oracle and the unchanged behaviour, in prose."
   }
   ```

   `kind`: feature | bugfix | refactor | maintenance | documentation. `requirement_delta`: none | added | modified | removed | mixed. It names a change in behavior: a task that only guards behavior the product already has - backward compatibility, "stays as before" - is `none`, even when this Change writes that requirement down for the first time; its Red is already-green, which makes it superseded - nothing is set - and its test stays as regression. `forbidden_paths` narrows the task's product scope; on the `code` route never forbid `tests/**` - declare writes the Red test there.
3. To change a task, call `artifact write` again with the same `identity` and only the fields that change.
4. Order `depends_on`. A task that promises a requirement delta (`requirement_delta` other than `none`) turns its own Red green, so on the `code` route it needs the product paths its tests exercise in `allowed_paths` - or it must depend on the task that changes them. Do not split "write the tests" from "implement" with the tests first.
5. For an implementation bug, derive tasks from observation, reproduction, exact existing spec refs, oracle, unchanged behavior, and scope with `requirement_delta: none`.
6. The tasks' `allowed_paths` become the Change's **write set** when Decompose closes: the Core computes it (the paths, the test side of the code roots, the specification Specify changed) and nothing outside it is written later - a path added to a task afterwards opens nothing. Keep each path inside the code of the capability this Change routes as primary: a path in another capability's `code_roots` is refused (`decomposed.ownership`) - narrow it; a file no capability owns (`pom.xml`) is allowed and shown to the human. When the product sets `workflow.human_gates: [spec, plan]`, the human accepts the set before the gate is recorded; a rejection comes back with a note, and Decompose runs again.

Do not copy normative spec text, hide a design choice inside a task, estimate primarily by lines of code, or modify production code.

## Gate

Every slice has a task and every slice requirement is covered by a resolvable task, every task has a test oracle and `context_budget`, spec and blocking Decisions are accepted, and scope has not expanded. Declared `allowed_paths` must stay inside Declare/Implement write globs for the Change `route` (`code` default: tests/src; `docs`: `docs/spec/**` and `CHANGELOG.md`; `ops`: `deploy/**`, `docs/ops/**`, `ops/**`). `docs`/`ops` must not list `src/**` or `tests/**`. Exceeding the budget fails `decomposed`.
