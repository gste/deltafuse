---
name: verify
description: Verify traceability and cross-artifact convergence for a DeltaFuse Change from the Core's summary; raise an issue for what is wrong, else say done - the Core archives the converged Change.
---

# Verify

Read what the Core computed about the Change and say whether something is wrong with it, before it leaves the active context.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Verify writes nothing: no report, no verdict line. Do not auto-accept Decisions or merge; merge/push is a Human Gate, do not git push.

`converged` is the Core's: it holds when every earlier gate holds on the current tree, the whole suite passed, no issue is open and no capability is a draft. When you say `done` (the requirement `converged.done`), the Core records `converged` and moves the Change to `docs/archive/changes/` with its intake sources; there is no archive step of yours.

## Context

Read `coverage.yaml`: the Core's map of every claim to its slice, tasks and evidence records; `sections` - each section the Change adds or modifies, with the tasks that deliver it and the tests their Red froze; and `task_evidence` - per task, what its Red and Green records say as the Core judged them, what the whole suite on the current tree says, and `problems`. Also read `spec-delta.md`, slice summaries, exact spec references and Decision statuses and answers. Open an evidence record, a task file or a source artifact only when a `problems` entry names it, or for a gap you found.

## Procedure

1. Check `raw source -> CR claim -> slice -> requirement -> task -> test -> result` from `coverage.yaml`: every claim has a slice, a task and evidence; every section of the difference a task and frozen tests. When `workflow.trace_claims: warn` is set, the Core writes every Expectation/Constraint claim `coverage.yaml` has no test for to `evidence/verification/trace_warnings.yaml` when it records `converged`; read that list - it is advisory.
2. Check every declared delta projection and unchanged invariant, and that blocking Decisions are answered and their consequences are in the specification.
3. Take Red/Green evidence, the suite result and the frozen oracle from `task_evidence`; do not open each record to check it again, and do not write the claim-to-evidence mapping by hand: the Core writes it.
4. If something is wrong - a claim no task carries, a requirement the specification lacks, a test that does not test the claim, scope drift, a Decision not reflected, a defect that did not reproduce - do not repair it silently: raise it with `deltafuse issue <change-dir> --note "<what is wrong and where>"` and stop. The human returns the Change to the step that fixes it, dismisses the issue, or closes the Change.
5. Otherwise say `done`. A cancelled or superseded task owes no Green; do not fake one.
6. Do not archive or move the Change yourself: the Core closes it.

Archive is provenance, not default implementation context. Do not delete completed task history.

For `route: docs` or `ops`, Verify is spec/file traceability without product pytest.
