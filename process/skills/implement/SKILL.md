---
name: implement
description: Implement one DeltaFuse task against accepted specification and a frozen declared Red oracle, then record Green evidence. Use only after /declare has confirmed Red.
---

# Implement

Make one declared Red oracle Green with the smallest compliant production change.

This file binds the Worker to an LLM for one step; it is not the Core. The protocol that selects this step and records it is `/run`. Write only this step's artifacts (see Procedure). Do not auto-accept Decisions or merge.

The `implemented` gate covers every task of the Change: implement the task the Core names, then the next. A later task moving the product does not make an earlier task's Green stale: the Core runs the whole suite once on the final tree, in the `done` that records the gate, and every frozen test must pass there.

## Context

Read one task, exact spec references, frozen target test, Red evidence, allowed production files/symbols, and only required local dependencies.

Do not change specification, Decisions, task scope, target oracle/assertions, or unrelated code.

## Procedure

1. Verify the task's Red evidence (what declared it) matches the frozen target.
2. Implement the minimum production change inside allowed scope.
3. Ask the Core for Green: `deltafuse evidence <change-dir> --phase green --task <task-id>`, with no command. The Core runs the tests the task's Red froze - those and nothing else, with the human's `workflow.tests` - and accepts Green when every one of them passed and a product file of the task's `allowed_paths` (not a test) differs from what Red found. A Green without a change of the product proves nothing and is refused.
4. The whole suite is not yours to run: the Core runs it in `done` once every task has its Green (`next` shows the command and its timeout as `run`), and the gate waits for it to pass - fix what it names, then `done` again. To see early whether a change broke another test, ask for a run on the current tree: `deltafuse evidence <change-dir> --phase suite` (another task's Red tests count as expected there).
5. `changed_paths` must stay inside `PHASE_CONTRACTS` Implement write scope and the task's `allowed_paths`. That Green is what implements the task; nothing else is set.
6. A task with `requirement_delta: preserves` (a refactoring, a dependency update) has no Red and no Green: change the product under its `allowed_paths`, keep every test as it is, and the step ends - the Core checks the product changed since the `decomposed` gate and the tests it found stand (`implemented.preserves`), then runs the whole suite.

If implementation requires a new requirement, Decision, target change, undeclared path, or material scope expansion, raise it with `deltafuse issue` and stop (`/run`). Never edit a test merely to obtain Green: Red froze each test it saw fail - its body, decorators and what it relies on in its module - with every `conftest.py` on its path and the modules Red declared, and the Core refuses a Green over a changed copy. Green runs the frozen tests on their own, so they must pass without help from other tests. Adding new tests is fine - in the same file too for Python, whose Red freezes each failed test; a Java or Kotlin test file Red froze is frozen whole, so add new JVM tests in a new test file; put a new fixture next to the new test rather than in a `conftest.py` on the frozen test's path. If the declared oracle itself is wrong - it contradicts the accepted spec or itself, so no product code can pass it - do not edit it: implement the product change, record Green against the oracle as declared (it fails, and the Core keeps that record for the human), then raise it: `deltafuse issue <change-dir> --task <id> --note "<which tests and why>"`, and stop; the human settles it. Do not record Red in Implement.

For `route: docs` or `ops`, write only the task `allowed_paths` (spec/changelog or ops/deploy files). Do not patch product `src/**`.
