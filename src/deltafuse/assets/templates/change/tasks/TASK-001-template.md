---
id: TASK-001
change: CHG-000-example
slice: SLICE-01
kind: feature
depends_on: []
requirement_delta: none
spec_refs:
  - docs/spec/context.md
design_ref: null
allowed_paths: []
forbidden_paths: []
context_budget:
  max_tokens: 64000
  max_files: 24
---

# Task outcome

## Outcome

One independently verifiable result.

## Test oracle

- GIVEN ...
- WHEN ...
- THEN ...

## Unchanged behavior

- ...

## Verification

- Tests: the files this task's Red adds or changes under its `allowed_paths`. The Core runs them with `workflow.tests.select` and the whole suite with `workflow.tests.suite`; the task names no command.
