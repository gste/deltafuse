---
name: declare
description: Declare what must become true for one DeltaFuse task by writing a Red oracle that fails on unchanged production code. Use before /implement.
---

# Declare

Declare the behavior that must become true. That is the point of writing Red tests before Implement.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not auto-accept Decisions or merge.

The `declared` gate covers every task of the Change: declare the task the Core names, then the next. An authentic Red record is what declares a task - nothing else is set.

## Context

Read one task, exact spec references, reproduction and unchanged behavior, relevant test conventions/fixtures/helpers, and only public product interfaces needed to express the oracle.

Do not read implementation internals unless the oracle cannot otherwise be expressed. Do not change production code, specification, Decisions, or the task's expected behavior.

## Procedure

1. Confirm task dependencies and normative references are ready.
2. Freeze the declared oracle from the task and specification: what must become true.
3. Add or modify the smallest automated test that demonstrates the missing behavior or defect. Name the claim it proves: put the claim id in the test's own name (`test_cr013_...`), or add a `# covers: CR-013` comment inside it when the name cannot.
4. Run that test against unchanged production code by calling the kernel, not by hand-writing YAML:
   `deltafuse evidence <change-dir> --phase red --task <task-id> -- <command>`. The Core records the changed files itself (`--changed-path` is optional).
5. Authentic Red is two exit codes at once: the test command exits non-zero because the behavior is missing, and `deltafuse evidence` exits 0 because it recorded that failure as `failure_category: behavioral-mismatch`. A test that could not run - compilation, import, collection, fixture, environment, or `_`-prefixed internals - is not Red: `deltafuse evidence` exits non-zero and the task is not declared. Each Red test must fail because the behavior is missing, not on an error in its own code (a name it never bound, an operator between built-in values on a line that uses nothing from the product): `deltafuse evidence` refuses such a Red and names the test and line - fix the test. Red is judged on this task's own tests only: the test files Declare wrote, or, for a test already committed, the file or class the command names (`pytest tests/test_x.py`, `mvn test -Dtest=CalcTest`) - never a test another task's Red already recorded as failing, even in the same file or the same run. A failure of another test is not this task's Red (when the Core names the task whose Red holds the test, write this task's own failing test), a test that fails on a missing data file or an uninstalled package is not Red, and a run whose tests were all skipped or xfailed is not already-green. Run the tests with the product's test runner (pytest, Maven, Gradle), not `python <file>.py`.
6. `changed_paths` must stay inside the Declare write scope (`tests/**` - under `workflow.code_roots` the product's test roots instead, such as `src/test/**` of a Maven module, as the step's `write` lists them - and Red evidence) plus the product paths this task's `allowed_paths` declares. On a compiled language the test cannot reference what does not exist yet: add the signature first (a stub that throws), then take Red against it - the stub is the only product file Declare writes, and it must already be in `allowed_paths` (Decompose declares it; Declare cannot write `tasks/**`); if it is not, stop and return the task upstream. Every other production `src/**` path is written in Implement, after Red is recorded.
7. The Red record declares the task; there is no status to set, by command or by hand.

If invalid, environment-blocked, or not reproduced, stop and return that outcome upstream. If the public oracle already passes, record it as Red anyway (`deltafuse evidence` writes `already-green`): for a task with `requirement_delta: none` earlier work already meets it - that Red makes it superseded, nothing is set, and its test stays as regression; for a task that promises a requirement delta, stop and report it, the human settles it. Never proceed to Implement on an already-green Red. Do not access `_`-prefixed product internals or weaken assertions to manufacture Red. A test another task's Red froze is that task's oracle: leave it as frozen and write a new test. A task the human reopened (the step's instruction names `reopened/<task>.<n>/` and the human's note) has its product files back as the `declared` gate found them: correct the oracle only where it contradicts the accepted specification or itself - not to suit the current code - and record Red against them.

For `route: docs` or `ops`, record a file or schema oracle in `evidence/red/` instead of product pytest; do not list `src/**` or `tests/**`.

Optional: add Hypothesis-class property tests as extra oracles for an invariant. Skip if no local runner. PBT does not replace the GWT example Red test or the independent hidden suite. Do not add `.kiro` or Cucumber as Declare.
