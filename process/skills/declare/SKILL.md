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
4. Ask the Core for Red: `deltafuse evidence <change-dir> --phase red --task <task-id>`, with no command - the Core builds it from the human's `workflow.tests` and runs the test files written since Decompose (the task's own, when its `allowed_paths` name them). Do not run the tests yourself to decide; the Core's run is the evidence.
5. The Core reads the runner's report test by test. Red is a test that fails on an assertion about the product's behavior, or on an exception thrown in product code (a stub that throws, in Java `UnsupportedOperationException`, in Python `NotImplementedError`). Not Red, and `deltafuse evidence` exits non-zero naming the test, the exception and its `path:line`: an exception in the test's own code or its helper (a missing attribute or function of the product called from the test line, `None` dereferenced on the test line, a connection refused, a missing data file), an exception with no frame of the project (the framework, a context that does not start), a test that could not run (compilation, collection, a fixture, a class-level setup), or none of the task's tests in the report. The way out is the same in every language: make the test fail on an assertion about the product (`assertNotNull`, `assert x is not None` before using a value), and when a symbol of the product is missing, write the stub that throws in the task's `allowed_paths` first. A test another task's Red already recorded as failing is that task's, even in the same file. A run whose tests were all skipped or xfailed is not already-green.
6. `changed_paths` must stay inside the Declare write scope (`tests/**` - under `workflow.code_roots` the product's test roots instead, such as `src/test/**` of a Maven module, as the step's `write` lists them - and Red evidence) plus the product paths this task's `allowed_paths` declares. A test cannot reference what does not exist yet - in any language: add the signature first (a stub that throws), then take Red against it - the stub is the only product file Declare writes, and it must already be in `allowed_paths` (Decompose declares it; Declare cannot write `tasks/**`); if it is not, stop and return the task upstream. Every other production `src/**` path is written in Implement, after Red is recorded.
7. The Red record declares the task; there is no status to set, by command or by hand.

A task with `requirement_delta: preserves` has no Red: `next` does not name it in Declare, and `deltafuse evidence` refuses it. If invalid, environment-blocked, or not reproduced, raise it with `deltafuse issue` and stop (`/run`). If the public oracle already passes, record it as Red anyway (`deltafuse evidence` writes `already-green`): for a task with `requirement_delta: none` earlier work already meets it - that Red makes it superseded, nothing is set, and its test stays as regression; for a task that promises a requirement delta, stop: `next` halts for the human, who settles it. Never proceed to Implement on an already-green Red. Do not weaken assertions to manufacture Red. A test another task's Red froze is that task's oracle: leave it as frozen and write a new test. A task the human returned to Declare (the step's instruction carries the human's reason) has its product files back as the `declared` gate found them: correct the oracle only where it contradicts the accepted specification or itself - not to suit the current code - and record Red against them.

For `route: docs` or `ops`, write the check file `docs/changes/<change>/checks/<task-id>.py`: a script that exits 0 when the docs or ops result is there and non-zero while it is not. The Core runs it with the human's `workflow.tests.check` on `--phase red` and freezes it; do not list `src/**` or `tests/**`.

Optional: add Hypothesis-class property tests as extra oracles for an invariant. Skip if no local runner. PBT does not replace the GWT example Red test or the independent hidden suite. Do not add `.kiro` or Cucumber as Declare.
