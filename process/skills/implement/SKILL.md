---
name: implement
description: Implement one DeltaFuse task against accepted specification and a frozen declared Red oracle, then record Green evidence. Use only after /declare has confirmed Red.
---

# Implement

Make one declared Red oracle Green with the smallest compliant production change.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not auto-accept Decisions or merge.

The `implemented` gate covers every task of the Change: implement the task the Core names, then the next. A later task moves the product, so an earlier task's Green and regression go stale; when the Core says to record a task's evidence again on the current tree, record it again - nothing else.

## Context

Read one task, exact spec references, frozen target test, Red evidence, allowed production files/symbols, and only required local dependencies.

Do not change specification, Decisions, task scope, target oracle/assertions, or unrelated code.

## Procedure

1. Verify the task's Red evidence (what declared it) matches the frozen target.
2. Implement the minimum production change inside allowed scope.
3. Record Green with the kernel, not by hand-writing YAML:
   `deltafuse evidence <change-dir> --phase green --task <task-id> -- <target-command>`. The Core records the changed files itself (`--changed-path` is optional).
4. Record regression the same way (`--phase regression`) over the product's whole test suite - the command `workflow.test_commands` declares, or the bare runner (`pytest`, `mvn test`, `gradle test`). Only output and logging options may be added to it (`-q`, `-x`, `--tb=short`, `-B`, `--offline`, `--no-daemon`); anything that could select tests, modules or profiles is refused whether the Core knows the option or not (a test file, `-k`, `-c`, `-Dtest=`, `-pl`, `-f`, `-P`, any other `-D`) - a suite that needs such an option is declared with it in `workflow.test_commands`. The runner fills `exit_code`, `failure_category`, and `base_revision`. A run that ran no test is refused; with Gradle add `--rerun`, or a test task left `UP-TO-DATE` since Green runs nothing. A run over part of the suite is refused, and so is one where any test failed or did not run, whatever its exit code: fix what broke, never leave it out.
5. `changed_paths` must stay inside `PHASE_CONTRACTS` Implement write scope and outside the task `forbidden_paths`. For both Green and regression the test command exits 0 and `deltafuse evidence` accepts the record - it exits 0 only when the run is authentic and every check it owns passed. Green must pass the very tests the Red record lists as failed. That Green and regression are what implement the task; nothing else is set.

If implementation requires a new requirement, Decision, target change, undeclared path, or material scope expansion, stop and return the Change upstream. Never edit a test merely to obtain Green: Red froze each test it saw fail - its body, decorators and what it relies on in its module - with every `conftest.py` on its path and the modules Red declared, and the Core refuses a Green over a changed copy. Green also runs the frozen tests on their own, so they must pass without help from other tests or `-p` plugins. Adding new tests is fine - in the same file too for Python, whose Red freezes each failed test; a Java or Kotlin test file Red froze is frozen whole, so add new JVM tests in a new test file; put a new fixture next to the new test rather than in a `conftest.py` on the frozen test's path. If the declared oracle itself is wrong - it contradicts the accepted spec or itself, so no product code can pass it - do not edit it: implement the product change, record Green against the oracle as declared (it fails, and the Core keeps that record for the human), then report the task blocked with the reason - which tests and why (`/run` says how) - and stop; the human settles it. Do not record Red in Implement.

For `route: docs` or `ops`, write only the task `allowed_paths` (spec/changelog or ops/deploy files). Do not patch product `src/**`.
