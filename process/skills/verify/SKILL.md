---
name: verify
description: Verify traceability and cross-artifact convergence for a DeltaFuse Change; the Core archives its complete package once it converged. Use after all tasks are implemented or for an explicit no-op/not-reproduced closure.
---

# Verify

Prove that the Delta was fully fused before removing the Change from active context.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not auto-accept Decisions or merge; merge/push is a Human Gate, do not git push.

Verify writes `verification.md` and the verification run. When both hold, the Core records `converged` and moves the Change to `docs/archive/changes/` with its intake sources; there is no archive step of yours.

## Context

Read `coverage.yaml`: the Core's map of every claim to its slice, tasks and evidence records, and `task_evidence` - per task, what its Red, Green and regression records say as the Core judged them (its state, result, current tree or stale, and `problems`). Also read `spec-delta.md`, slice summaries, exact spec references and Decision statuses. Open an evidence record, a task file or a source artifact only when a gate error or a `problems` entry names it, or for a gap you found.

## Procedure

1. Verify `raw source -> CR claim -> analysis -> slice Delta -> requirement -> task -> test -> result` coverage from `coverage.yaml`: every claim has a slice, a task and evidence paths. When `workflow.trace_claims: warn` is set, the Core writes every Expectation/Constraint claim `coverage.yaml` has no test for to `evidence/verification/trace_warnings.yaml` when it records `converged`; read that list and check it by hand - it is advisory, not a gate failure.
2. Check every declared delta projection and unchanged invariant.
3. Confirm blocking Decisions are terminal and accepted normative consequences exist in spec.
4. Take Red/Green/regression evidence, allowed paths and the frozen oracle from `task_evidence` in `coverage.yaml`; do not open each record to check it again.
5. Record the Change-level run - the `converged` gate requires it: `deltafuse evidence <change-dir> --phase verification -- <full test command>` writes `evidence/verification/run.yaml` with the current tree of `docs/spec/**` and the product code roots. The full test command runs the whole suite, not a chosen part of it: the command `workflow.test_commands` declares, or the bare runner with output options only (anything that could select tests, modules or profiles is refused; a suite that needs such an option is declared in `workflow.test_commands`). The gate refuses a run over part of the suite, a run where any test failed or did not run whatever its exit code, and a run that did not pass every test the Change's Red and regression records name. A test that still fails is fixed, never left out of the command. A run that ran no test is refused; with Gradle add `--rerun`. Do not write the claim-to-evidence mapping in `coverage.yaml` by hand: the Core writes it.
6. The `converged` gate checks that `spec-delta.md` `added`/`modified` paths still exist under `docs/spec/**` and that `removed` paths are gone; do not treat archive as a spec merge.
7. Write `verification.md` with a `- Outcome:` line holding exactly one verdict: `converged`, or an exact gap - `tasks-missing`, `spec-gap`, `test-gap`, `scope-drift`, `decision-gap`, `not-reproduced`. The `converged` gate reads that line, so a gap verdict refuses the gate; the placeholder line of the framework's template `process/templates/change/verification.md` (its `- Outcome:` line lists every verdict at once) is not a verdict - write one. A cancelled or superseded task owes no Green; do not fake one.
8. For a gap, stop; do not repair it silently. The Core then halts for the human; for `spec-gap` and `tasks-missing` the human may reopen the Change for Analyze, so name in `verification.md` exactly what the specification lacks and which file holds it, or which claims no task carries and which task tests them. For `not-reproduced`, stop and report: the human closes the Change.
9. Do not archive or move the Change yourself: the Core closes it.

Archive is provenance, not default implementation context. Do not delete completed task history.

For `route: docs` or `ops`, Verify is spec/file traceability without product pytest.
