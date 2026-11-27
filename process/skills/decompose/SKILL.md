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

Read one specified slice and its `spec-delta.md`, exact accepted spec references, optional `design.md`, capability dependencies, compact code/test index or narrowly selected files, and existing task IDs/dependencies.

Do not read all raw intake, the entire spec/codebase, or unrelated Changes/tasks.

## Procedure

1. Create each task with the Artifact Writer, one call per task: `deltafuse artifact write --kind task --change <change-dir> --input <file.json>` (or the host's `artifact_write` tool with the same fields); put the JSON file under `.deltafuse/tmp/` at the product root (not inside the Change directory). The Core writes `id`, `change` and the file itself. Never write this file by hand: the leash refuses it. A refused field comes back with its reason - fix that field and call again. The Core also adds the task to `change.yaml`.
2. Give each task one verifiable outcome that fits one implementation context. The input, with ids `TASK-001`, `TASK-002`, … (digits only):

   The input's fields, their valid values and what the Core already knows are the `form` the Core hands out with the requirement; fill it in and pass it to `deltafuse artifact write`.

   `requirement_delta` is the task's proof:
   - `changes` when a `spec_ref` of the task is a requirement this Change adds or modifies (the Writer checks it against the Core's difference): Red, then Green.
   - `none` when the requirement stands: its Red fails before the fix, then Green - or a task that only guards behavior the product already has (backward compatibility, "stays as before"), even when this Change writes that requirement down for the first time; its Red is already-green, which makes it superseded - nothing is set - and its test stays as regression.
   - `preserves` when the behavior stays and the product changes - a refactoring, a dependency or build update: no Red and no Green, the whole suite before (`decomposed`) and after (`implemented`). Its `allowed_paths` name product files (sources, `pom.xml` when `workflow.code_roots` holds it) and no test - it keeps every test as it is; its `spec_refs` name at least one requirement it keeps (`file#anchor`), none this Change adds or modifies. A refactoring that must also change a test is two tasks, or two Changes.
3. To change a task, call `artifact write` again with the same `identity` and only the fields that change.
4. Order `depends_on`. A task that promises a requirement delta (`requirement_delta: changes`) turns its own Red green, so on the `code` route it needs the product paths its tests exercise in `allowed_paths` - or it must depend on the task that changes them. Do not split "write the tests" from "implement" with the tests first.
5. For an implementation bug, derive tasks from observation, reproduction, exact existing spec refs, oracle, unchanged behavior, and scope with `requirement_delta: none`.
6. The tasks' `allowed_paths` become the Change's **write set** when Decompose closes: the Core computes it (the paths, the test side of the code roots, the specification Specify changed) and nothing outside it is written later - a path added to a task afterwards opens nothing. Keep each path inside the code of the capability this Change routes as primary: a path in another capability's `code_roots` is refused (`decomposed.ownership`) - narrow it; a file no capability owns (`pom.xml`) is allowed and shown to the human. When the product sets `workflow.human_gates: [spec, plan]` - or a task names a test file that was there before the Change (`existing_tests`) - the human accepts the set before the gate is recorded; a return comes back with the human's reason, and Decompose runs again: change the set as it says (the same set again is refused). Each section the Change adds or modifies needs a live task with `requirement_delta: changes` that cites it (`decomposed.delta`). A test there before the Change is frozen: a task changes it only by naming its file in `allowed_paths`; add a new test in a new file (JVM) or beside the old ones (Python).

Do not copy normative spec text, hide a design choice inside a task, estimate primarily by lines of code, or modify production code.

## Gate

Every slice has a task and every slice requirement is covered by a resolvable task, every task has a test oracle and fits the product's context budget, spec and blocking Decisions are accepted, and scope has not expanded. Declared `allowed_paths` must stay inside Declare/Implement write globs for the Change `route` (`code` default: tests/src; `docs`: `docs/spec/**` and `CHANGELOG.md`; `ops`: `deploy/**`, `docs/ops/**`, `ops/**`). `docs`/`ops` must not list `src/**` or `tests/**`. Exceeding the budget fails `decomposed`.
