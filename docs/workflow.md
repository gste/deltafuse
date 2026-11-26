# Workflow

[**English**](workflow.md) | [Русский](workflow.ru.md)

DeltaFuse establishes a specification-driven, context-sliced development lifecycle. Every modification is processed through strictly bounded steps, deterministic evidence, and cross-artifact convergence.

```text
Request -> Analyze -> Delta -> Fuse -> Converge
```

---

## Lifecycle Overview

```text
Intake
  -> Analyze
  -> Specify
  -> Decompose
  -> Declare
  -> Implement
  -> Verify
```

---

## 1. Intake

### Purpose
Normalize an incoming raw request (issue, chat transcript, bug report, review note) into an immutable, structured Change package without consulting product specification or source code.

### Context Contract
- **Allowed Read Scope**: Raw user prompt, issue text, logs, bug attachments.
- **Forbidden Read Scope**: `docs/spec/**`, repository source code, existing tasks.

### Rules
1. Allocate a unique Change ID matching `CHG-[0-9]{3,}(-[a-z0-9-]+)?` (e.g., `CHG-001-user-auth`).
2. Open the Change with `deltafuse new <product-root> --title "<title>" --intent <intent>`: the Core gives its id, `CHG-<yyyymmdd>-<words of the title>-<4 hex>` (never one another Change in the tree carries), and writes `change.yaml` (`id`, `title`, `intent`, `route`) and an empty `request.md`.
3. Write the request through the Artifact Writer (`artifact write --kind request`): its `claims` - every material statement of the sources, one `{kind, text}` each, `kind` one of `observation`, `expectation`, `constraint`, `hypothesis` - its `sources` (the files under `docs/intake/`), and the prose body (normalized context, provenance, non-functional requirements, uncertainties). The Core numbers the claims `CR-001`, `CR-002`, … in that order and writes them into the frontmatter of `request.md`; no expression reads claims out of prose (3.4 П10).
4. The Intake step must never guess implementation details or propose architecture.

### Gate
- The Worker says Intake is done (`deltafuse done`): Intake is an open step, only the Worker knows the last claim is written.
- `request.md` holds at least one claim in its frontmatter (`intake.request`). Once the `intake` gate is recorded the claims are fixed. `intent` is a label for people (the board shows it), written until Analyze closes; no gate reads it. The sections of `docs/spec/**` the Change's specification difference is taken against are kept by the record `deltafuse new` writes, as the product's `HEAD` holds them (the disk's without git): an edit of the specification after `new`, or one not committed before it, is the Change's difference.
- Neither `docs/spec/**` nor product source code was read during this step.

---

## 2. Analyze

### Purpose
Route the claims to capabilities from `docs/spec/_capabilities.yaml`, bound each primary capability's slice, detect contradictions, and formulate architectural decisions.

### Pass A: Routing
1. Read `request.md`, `docs/spec/_capabilities.yaml`, and compact global policy summaries.
2. Route every claim of the request exactly once to the capability that owns its behaviour (`primary_capability`), with the capabilities it only uses (`related_capabilities`):
   - **Matched**: claim maps cleanly to an existing capability;
   - **Ambiguous**: claim spans or conflicts across multiple capabilities (a Decision);
   - **Capability-Gap**: claim requires behavior not covered by any existing capability.
3. Write `routing.yaml` with `artifact write --kind routing`; the form `next --json` hands out lists the claims and the catalogue's capabilities. A claim the request lacks, a capability the catalogue lacks, a claim left unrouted are refused at the write.

Routing is always the first Analyze write. `deltafuse next` names one Analyze requirement at a time: `analyzed.routing`, then `analyzed.slices` for each uncovered routing primary capability. Two capabilities never share one requirement. The `analyzed` gate is recorded by `done` once every requirement holds. Analyze does not skip Specify and does not auto-accept Decisions.

### Pass B: Slice Analysis
For each capability slice:
1. Load only the specification modules referenced by the capability.
2. A slice is the group of the claims routed to one primary capability, named by it: `slices/<capability>.md` (`artifact write --kind slice`, identity the capability). The Core writes its `id` and `claims` from the routing - a slice cannot drift from it; the Worker writes its prose (scope, the behaviour that stays, risks) and may narrow `spec_refs` (default: the capability's `spec` in the catalogue). A two-capability Change has two slices.
3. What the Change does is read from its artifacts, not written as a separate delta: the specification difference the Core computes (Specify), each task's `requirement_delta` and `allowed_paths` (tasks, tests, implementation), the write set and the evidence records; the gates read those.
4. Optionally record analysis narrative in `analysis.md`. The `analyzed` gate does not require it.
5. The Core writes `coverage.yaml` from routing and slice frontmatter when it records the gate. Workers do not hand-write the matrix.

### Change Invariants
- A Change whose specification difference is empty does not alter the accepted specification (an **Implementation Bug**, a **Refactoring**, a dependency update). **Specify** is still a step: each slice says `done` with nothing written. The human is asked about the specification only when the difference is not empty, or when it is and a claim of kind `expectation` expects a new behaviour (they accept that the requirements stand, or return the Change to Specify).
- A Change that adds, modifies or removes a section of `docs/spec/**` passes through **Specify** and the human's verdict.
- A new capability goes into `_capabilities.yaml` as a draft (`deltafuse capability propose`) that the human makes active with the specification (Human Gate: Capability Boundary).
- A proposed Decision (`docs/decisions/DEC-*`, `status: proposed`) halts every gate of the Change (`open.decisions`) until the human answers.

### Analytical Outcomes
- **Feasible**: all claims routed, every primary capability has its slice, ready for specification or Declare.
- **Decision Required**: architectural or product uncertainty identified; create `docs/decisions/DEC-NNNN-*.md` in `status: proposed`; the Change halts until the human answers.
- **Capability Gap**: new capability required; propose it with `deltafuse capability propose <domain>.<name> --summary "…" --spec docs/spec/<domain>/<name>.md --change <change-dir>`, which the Core records in `_capabilities.yaml` as `status: draft`, with a record in the Change's journal that vouches for that one catalog entry. Routing accepts a draft, and the slice may cite the spec file the draft promises in `spec_refs` even though Specify has not written it yet - both the Artifact Writer and the `analyzed` gate allow exactly that path while the capability is a draft. The human makes it `active` when accepting the specification: `deltafuse decide <change-dir> --spec --status accepted` writes `status: active` for every draft the Change routes into, in the human's record of that verdict; `specified` and `converged` refuse to close while a capability the Change routes into is still a draft.
- **Duplicate**: Change duplicates an existing active or archived Change; stop and report: the human closes it with `deltafuse decide <change-dir> --close --status duplicate --note "<the other CHG-NNN>"`.
- **Rejected**: Request conflicts with core architecture or is unfeasible; stop and report: the human closes it with `deltafuse decide <change-dir> --close --status rejected --note "<why>"`. A terminal status written into `change.yaml` by hand is not one (docs/state-machine.md).

### Decision Convergence Loop
If decisions are required:
```text
Analyze -> Draft DEC-NNNN (proposed) -> Human Gate -> Decision (accepted/rejected) -> Re-analyze
```
Analysis repeats iteratively until zero blocking decisions remain in `proposed`.

### Gate
- The `analyzed` gate is recorded.
- `routing.yaml` validates against `routing.schema.yaml`.
- A claim that adds a new name to a family another capability's specification lists - a name in backticks of exactly two parts joined by one dot, `family.member` (an event or key name), that no live spec holds yet, while that capability's spec holds others of the family - needs that capability as a primary: the gate refuses the routing unless a claim of the routing has that capability as primary, and names the claim, the name and the spec line - route the claim that adds the name there. A related capability gets no slice, so nothing it owns would change (bench case M04: the audit event catalogue). A package or property prefix (`ru.`, `com.`, `spring.`) is not a family, and a name of three or more parts (`ru.bank.Document`, `spring.datasource.url`) is not read as a member of one.
- `coverage.yaml` validates against `coverage.schema.yaml`.
- Each slice validates against `slice.schema.yaml`.
- Zero unresolved blocking decisions.
- The `analyzed` gate does not close until routing, slices, and coverage are on disk. Every distinct `primary_capability` in `routing.yaml` must have at least one slice file with that `primary_capability`.
- Set `route` on `change.yaml` and `routing.yaml` to `code` (default), `docs`, or `ops`. Missing `route` is `code` (S02/S03). `docs`/`ops` still pass Specify; they do not take product pytest or `src/**` writes.
- Unknown top-level keys on `routing.yaml` and `coverage.yaml` (including `schema_version`) do not fail `analyzed`. Two slice files do not satisfy Specify without live `docs/spec/**`.
- `analysis.md` is optional. `analyzed` requires routing, slices, and coverage, not a summary file.

---

## 3. Specify

### Purpose
Apply analyzed specification deltas to the authoritative product specification in `docs/spec/**`, or verify that the accepted specification is unchanged.

### Context Contract
- **Allowed Read Scope**: named slice, `spec_refs` from `next`, accepted decisions, and `analysis.md` when present. Not the whole `docs/spec/**` tree.
- **Forbidden Read Scope**: Product implementation source code, unrelated specification modules.

### Rules
1. Write each slice's prose in `docs/changes/<change-id>/spec-delta.md` (one `## <capability>` section per slice, through the Artifact Writer); the difference itself - the sections added, modified and removed - is computed by the Core against the sections the `intake` gate recorded (3.4 П10).
2. Update normative requirement files under `docs/spec/**` in imperative, unambiguous language. Use RFC 2119 `MUST` / `MUST NOT` / `SHOULD` / `MAY` (or `ДОЛЖЕН` / `НЕ ДОЛЖЕН`). Prefer EARS: WHEN [condition] THE SYSTEM SHALL [observable behavior]. EARS is style, not a new file format and not a Specify gate.
3. Every new or modified requirement must be traceable to at least one `CR-*` claim. `deltafuse next` names one slice to specify (`spec_refs` only); `deltafuse done` records it. When every slice is specified and the delta passes the machine checks, `next` halts for the human's verdict, which records the `specified` gate. Every section the Change adds, modifies or removes must lie in those slice files.
4. If specification delta was marked with operation `none` during analysis (Implementation Bug), record explicit proof in `spec-delta.md` that existing specification already mandates the requested behavior.

### Gate
- `spec-delta.md` validates against `spec-delta.schema.yaml` and holds a section of prose for every slice.
- `docs/spec/_capabilities.yaml` validates against the capability schema and lists each slice's capability with live spec files.
- A Change whose difference is empty writes no spec-delta.md and cites nothing more in its slices: each task names the requirement it keeps in its `spec_refs`. An anchor is the id a heading of the spec file starts with (`## REQ-01 Title` -> `#REQ-01`, `## US-001 ...` -> `#US-001`; any uppercase prefix), a `REQ-*` / `SC-*` / `POL-*` id anywhere in the file, or an explicit `<a id>`. A refused anchor is reported with the anchors the file has.
- Specification changes reviewed and approved by human maintainer (Human Gate: Spec).
- Product source code is not required at this gate.
- EARS phrasing does not replace live `docs/spec/**` (F-010).
- Every section of the difference lies in a file of the slices' `spec_refs` (or that capability's catalog `spec:`). The human's allowance of a specification file (`decide --allow`) makes that file's text its base again; a section another Change's accepted specification records is that Change's.
- The verdict records the difference (`act.delta`) and the digests of the sections it and the slices cite; a section that moves afterwards stops every later gate.

---

## 4. Decompose

### Purpose
Decompose each specified slice into atomic, dependency-ordered task files inside `docs/changes/<change-id>/tasks/`.

### Context Contract
- **Allowed Read Scope**: Updated `docs/spec/**`, slice definitions, target test suite signatures.
- **Forbidden Read Scope**: Full codebase exploration.

### Atomic Task Contract
Each task is `tasks/TASK-NNN.md`, written with `artifact write --kind task` (the Core numbers it, or the Worker names `identity: TASK-NNN`). The Core writes `id` and `change`; the Worker's fields are the ones the form of `decomposed.tasks` lists:
```yaml
---
id: TASK-001
change: CHG-001-user-auth
slice: identity.auth
title: Validate credentials and issue an access token
depends_on: []
requirement_delta: changes
spec_refs:
  - docs/spec/identity/authentication.md#REQ-AUTH-001
allowed_paths:
  - src/identity/auth/login.py
  - tests/identity/auth/test_login.py
---
```
`slice` is the capability whose requirements the task delivers; `requirement_delta` is `changes` when the task delivers a requirement this Change adds or modifies (one of its `spec_refs` is in the Change's difference - checked at the write) `none` when the requirement stands as it is (its Red fails before the fix, or already passes and guards it), and `preserves` when the behaviour stays and the product changes - a refactoring, a dependency update: no Red and no Green; it lists product paths and no test, names a requirement it keeps and none this Change changes, and is implemented once the product under its paths changed since the `decomposed` gate and the tests the Change found stand (`implemented.preserves`); the whole suite before (`decomposed.baseline`) and after (`implemented.suite`) is its proof. The product's context budget (`context` in `.deltafuse/config.yaml`) bounds `spec_refs` plus `allowed_paths`, also at the write. A task is written until the `decomposed` gate is recorded; then only the human reopens Decompose.

The Markdown body defines the operational contract:
```markdown
# Task outcome

## Outcome
Validate credentials and issue an initial access token.

## Test oracle
- GIVEN valid user credentials
- WHEN authentication is requested
- THEN return HTTP 200 with access token
- GIVEN invalid password
- WHEN authentication is requested
- THEN fail with HTTP 401 Unauthorized

## Unchanged behavior
- Existing session revocation and refresh endpoints remain unaffected.

## Verification
- Tests: `tests/identity/auth/test_auth.py` (the Core runs them with `workflow.tests.select`, the whole suite with `workflow.tests.suite`; the task names no command)
```

### Gate
- Every task was written by the Writer (its shape, links, dependency graph and budget were checked then).
- Declared `allowed_paths` stay inside the slices' bounds (`decomposed.bounds`) and the primary capabilities' code (`decomposed.ownership`). When the gate is recorded the Core computes the Change's **write set** from them and keeps it in the record; with `plan` in `workflow.human_gates` the human accepts it first (`decomposed.plan`).
- The Worker says Decompose is done (`deltafuse done`) and the `decomposed` gate is recorded; every slice has a task.

---

## 5. Declare

### Purpose
Declare what must become true for one atomic task: freeze a Red oracle that fails on unchanged production code for the expected reason. Writing that Red test before Implement is the declaration.

### Context Contract
- **Allowed Read Scope**: Single `TASK-NNN.md`, target test file, public API signatures of target module.
- **Forbidden Read Scope**: Production implementation code under test.

### Rules
1. Implement the minimal test case in a test file the task's `allowed_paths` (or the Declare write scope) covers. The test cannot reference a symbol that does not exist yet - in any language: add the throwing stub first and take Red against it; the stub must already be listed in the task's `allowed_paths` (Decompose declares it, Declare cannot).
2. Ask the Core for Red: `deltafuse evidence <change-dir> --phase red --task <task-id>`, with no command (3.4). The Core takes the test files written since the `decomposed` gate (the difference of its code manifest and the disk; the task's own when its `allowed_paths` name them), fills `workflow.tests.select` with them, runs it and reads the runner's JUnit XML. Do not hand-write `evidence/red/*.yaml`. The Core stamps the file; the gate (`declared.red`) rejects unstamped YAML.
3. Each test of the task gets an outcome: an assertion that failed, or an exception whose top frame of the project is product code, is Red; an exception in the test's own code or a helper of it, one with no frame of the project, a test that could not run, or one the report does not name refuses Red, with the type, the message and `path:line`. Red is authentic when at least one test is Red and none is refused; a test another task's Red already holds is that task's.
4. The record (`evidence/red/<task-id>.yaml`, schema 4) carries `red` (`authentic`, `already-green`, or the refusal), `test_files`, every test with its outcome and frame (`tests.cases`), the tree (`tree`) and the frozen oracle (`red_oracle_tests`):
   ```yaml
   schema_version: 4
   change: CHG-001-user-auth
   task: TASK-001
   phase: red
   command: mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest=demo.AuthTest -DtrimStackTrace=false
   exit_code: 1
   result: expected-failure
   red: authentic
   test_files: [src/test/java/demo/AuthTest.java]
   tests:
     source: maven
     failed: [demo.AuthTest::expiredToken]
     cases: [{id: demo.AuthTest::expiredToken, red: product, type: java.lang.UnsupportedOperationException,
              frame: src/main/java/demo/Auth.java:12}]
   ```
5. The authentic Red declares the task; no status is set.
6. Optional: add Hypothesis-class property tests as extra oracles. Skip if no local runner. PBT does not replace the GWT example Red test or the independent hidden suite. Do not add `.kiro` or Cucumber.

### Gate
- Executable test fails with the expected failure signature, **or** the public oracle already passes and evidence result is `already-green`.
- Declare writes tests and the product paths the task's `allowed_paths` declares (the compiled-language stub): `declared.phase` judges what changed since the step began, and `declared.scope` refuses a path in no Change's write set.
- A test another task's Red froze is that task's oracle: `deltafuse evidence --phase red` refuses, before running anything, while any other task's frozen oracle no longer matches the tree; a task writes its own new test beside it.
- The Core computes `changed_paths` from the manifests (3.4 П2): the paths of the Change's write set changed since the step's boundary record, with or without commits in between; Specify's accepted specification is not Red's or Green's change, and a test committed mid-Declare still is.
- `evidence/red/<task-id>.yaml` exists and validates against `evidence.schema.yaml`.
- Every live task holds an authentic Red; `done` records the `declared` gate.
- Hidden / independent suites are not replaced by the agent's tests.
- Property-based tests are optional Declare extras; missing a local runner is skip, not a gate fail.

---

## 6. Implement

### Purpose
Author the minimal production code necessary to turn the failing test target green without introducing regressions.

### Context Contract
- **Allowed Read Scope**: Single `TASK-NNN.md`, Red evidence, target test, target implementation source file.
- **Forbidden Read Scope**: Unrelated modules and packages.

### Rules
1. Author only the production code required to satisfy the test assertions. The oracle Red was taken against is frozen: `evidence/red/<task-id>.yaml` carries `red_oracle_tests`, and a Green recorded over a changed oracle is refused. The unit is the test Red saw fail (`tests.failed`), not the file: its definition with decorators, and within its own module its class, the fixtures, helpers and imported names it refers to, and what pytest applies without naming it (`pytestmark`, hooks, autouse fixtures, module-level code). Frozen whole: every `conftest.py` from the test's directory up to the product root (declared or not, present or not - adding one counts), every other declared Python module without tests, and the pytest configuration files on that path. Comments, formatting and docstrings do not count. Adding tests, even in the same file, and editing code the frozen test does not refer to are allowed. Names are not followed into other modules: a helper module is frozen only if Red declared it. Java is frozen per file, not per method; per-method is deferred until verified on a real Maven/Gradle run. Green runs the frozen tests on their own (3.4: the Core's `select` with those tests only), so a new test that patches the product does not carry them. A Red without a runner report naming failed tests carries the older `red_oracle`, a hash of the declared files, and is checked that way.
2. Ask the Core for Green: `deltafuse evidence <change-dir> --phase green --task <task-id>`, with no command. The Core runs `workflow.tests.select` with the tests Red froze - those and nothing else, so a neighbour test or a plugin cannot help them, on the JVM too - and Green holds when every one of them passed and a non-test file of the task's `allowed_paths` differs from the Red's tree (B-5: a Green with no product change proves nothing). Do not hand-write evidence YAML.
3. The whole suite is the Core's: `done` runs `workflow.tests.suite` once on the tree when every task has its Green (`implemented.suite`) and records it as `evidence/suite/<16 hex of tree.code>.yaml`; it must pass, and every frozen test of a live task must be in its report and pass. The Worker may ask for a run on the current tree (`--phase suite`); the frozen Red tests of tasks without a Green are expected failures there, also another live Change's in the same tree (only this Change's own keep its `implemented` gate open). With Gradle the template carries `--rerun` (a test task left `UP-TO-DATE` leaves no fresh report).
4. The Green implements the task; no status is set, and a later task's change does not make it stale - the final suite run shows nothing broke.

### Gate
- Test target passes cleanly.
- `evidence/green/<task-id>.yaml` recorded by the Core and valid; the whole suite on the current tree (`evidence/suite/<16 hex of tree.code>.yaml`) passed.
- On `route: code`, the Green must answer a Red that actually failed. A Green whose matching Red is `already-green` proves no delta and does not close the gate; a task whose oracle is already met is closed instead: `superseded` when it changes no requirement (`requirement_delta: none`; the Core refuses it otherwise), or by the human when it promised one. A Change whose every requirement is already met closes on the no-op path (terminal `not-reproduced`). A declared oracle that Implement shows no code can pass (it contradicts the accepted spec or itself) is not edited and not re-declared from Implement: the Worker records Green against it as declared - the run fails, and the Core keeps the record for the human - and then raises it with `deltafuse issue <change-dir> --task <id> --note "<why>"` (in Implement the Core refuses it until the task has a Green it recorded no earlier than the task's Red, and while the oracle Red froze is changed); `next` halts for the human (`open.issues`), who settles it: `deltafuse decide <change-dir> --task <id> --status cancelled --note "<why>"` drops the task, `deltafuse return <change-dir> --to declare --task <id> --note "<why>"` puts the task's product files back as the `declared` gate found them (the gate copies them into the Change, `snapshots/<sha256>` named by content, and records the code manifest in its record) and voids `declared`: the task's Red taken before the return no longer counts (each Red and Green record carries `after`, the last journal record when it was taken), so the task is declared again while its Change is past Declare, and `deltafuse next` names the human's reason. Nothing is moved: the journal says what no longer counts.
- On `route: code`, the frozen oracle must be intact: the gate recomputes `red_oracle_tests` (or, on an older record, `red_oracle`) and refuses a difference, naming the test or the file that moved, so weakening the assertion during Implement does not produce a Green; and the frozen tests must have passed in the Green's own run of them.
- On `route: code`, each Green must have passed the tests its Red recorded as failing (`tests.failed`) and changed a non-test file of the task's `allowed_paths` since Red (`product_changed`, computed again from the two records' manifests).
- Every live task holds an authentic Green, and the suite on the current tree passes; `done` runs the suite and records the `implemented` gate.

---

## 7. Verify

### Purpose
Verify cross-artifact consistency across all layers of the Change package, verify that all tasks are green, confirm claim coverage, and archive the completed package.

### Traceability Verification
The Verifier checks that:
1. Every claim of `request.md` (`CR-*`) traces to its slice through `routing.yaml`.
2. Every claim traces to an accepted requirement in `docs/spec/**`, or the Change's difference to the specification is empty and no human verdict was asked (a Change whose requirements stand: a fix, a refactoring, a dependency update). Every section the Change adds or modifies is cited by a live task with `requirement_delta: changes` (`decomposed.delta`); `coverage.yaml` names each section with its tasks and the tests their Red froze (`sections`).
3. Every claim traces to at least one completed task in `coverage.yaml`.
4. Every task has verified `red` and `green` evidence artifacts, and the whole suite on the Change's final tree passed (`evidence/suite/`). The Core checks these records at the `implemented` gate and again at `converged`, and names any record at fault; the Verifier reads the trace from `coverage.yaml` - including `task_evidence`, the Core's per-task summary of those records, refreshed at the `implemented` gate - and opens a record only when that summary or a gate error names it, so this step's context does not grow with the number of tasks.
5. No task status is set: a task is cancelled by the human's verdict and superseded by its already-green Red. A claim whose tasks were all superseded converges on their Red: each such task holds an `already-green` Red (`requirement_delta: none`), the tests in it passed on the unchanged product and the whole suite must pass them again, so the claim needs no Green record. A superseded task without such a Red does not cover its claim, and a claim whose tasks were all cancelled still has no task.

### Convergence Analysis
1. The whole suite is the Core's: `done` ran it on the tree the `implemented` gate recorded, and Verify writes only the Change's own files, so it makes no run of its own.
2. The `converged` gate (`converged.suite`) reads the suite record of the gate's code tree (`evidence/suite/<16 hex of tree.code>.yaml`, the product's code roots: `workflow.code_roots`, else `src/**` and `tests/**`); on a new tree `done` runs the suite again. It refuses a run that did not pass every test the Change's Red records name (the Red tests of every task not cancelled, a superseded task's passing tests): a failing test is fixed, never left out.
3. Verify writes nothing and no prose of the Worker is read (3.4): `converged` holds on the Core's facts - every earlier gate on the current tree, the whole suite, no open issue, no draft capability - and the Worker's `done` of Verify (`converged.done`). A gap Verify finds - a claim no task carries, a requirement the specification lacks, a test that does not test its claim, scope drift - is raised with `deltafuse issue <change-dir> --note "<what is wrong>"`; `deltafuse next` then halts for the human, who returns the Change to the step that fixes it (`deltafuse return <change-dir> --to analyze|specify|decompose|declare|implement [--task <id>] --note "<why>"`), dismisses the issue (`deltafuse decide <change-dir> --dismiss <seq> --note "<why>"`) or closes the Change. A return voids the gate of that step and every later one; the reason goes into the step's instruction, and the same proposal as the human returned is refused (`<gate>.changed`).
4. `done` records `converged`. The gate fails if the accepted specification moved since the human's verdict (`converged.spec`), or a test the Change found changed since the baseline run froze it (`converged.suite`). Archive does not merge specification.

### Archiving
`deltafuse done <change-dir>` records `converged` and closes the Change at once (a human closes one that will not converge with `deltafuse decide <change-dir> --close`). Closing:
1. Writes the `archive` record (destination, reason, the intake sources it moves) into the Change's journal, then moves the complete Change directory from `docs/changes/<change-id>` to `docs/archive/changes/<change-id>` in one rename: if the directory cannot be moved (it is in use), the record stands and `deltafuse done` finishes the move.
2. Moves the intake sources the Change names in `source.intake_refs` from `docs/intake/` to `docs/archive/intake/` - never over an existing entry, and not while another active Change cites the same source.
3. Leaves the archived Change package as an immutable historical record.
4. Writes the record of a check of the tree (`.deltafuse/tmp/check/`) when the tree is the one its `converged` suite ran on and passed, and what the closed Changes pin stands: no second run is asked for.

### After a merge: `deltafuse check`
DeltaFuse vouches for a Change on the tree of its branch; a merge is an event of its own. A closed Change pins, from its own records: the sections of its accepted specification verdict (`act.delta`), the tests its Red froze (a Change whose `converged` gate is recorded), the requirements its tasks deliver, and its id. `deltafuse check <product-root>` judges every pin against the tree and runs the whole suite once:

- a section any act is on has one head - the act no act on it saw (`over`: a verdict and an allowance record the acts they saw when they are written) - and the disk holds its text; two acts that did not see each other are red (two accepted edits merged into one section, a conflict resolved with one side);
- a frozen test keeps its oracle and passes, unless an act that saw the freeze changed its file: the human's allowance of the file, or a converged Change that changed it under its gates (its baseline froze that test);
- the requirement a task with a standing frozen test delivers is in the specification;
- one directory per id; every journal intact;
- the rest of the suite passes, but for the Red tests of live tasks without a Green.

Exit 0 green, 1 findings, 2 cannot judge (not a product, the pin, no `workflow.tests` while tests are frozen, a blocked run). With `--ci` it writes nothing; CI runs it on every pull request (the merge ref) and push (`deltafuse-check.yml`). Locally it records the check of the tree, and a red one writes `docs/intake/check-<date>-<head>.md` (one per product; green removes one no Change took in). When no Change is active, `next` asks the Worker to run `check` while the tree has no record (`product.check`), and proposes a bugfix Change for the check's intake: the bugfix's baseline expects the tests the intake names, and its gates ask them to pass. A section red because the merged text is right is the human's allowance (`deltafuse decide <product-root> --allow <file> --note "<why>"`).

---

## Defect Classification (Bug Workflow)

### 1. Implementation Bug
- **Definition**: Production code deviates from existing accepted specification.
- **Workflow**:
  1. Intake opens a Change for the report (`deltafuse new`).
  2. Analyze verifies that existing specification already requires the expected behavior (`specification.operation: none`).
  3. Specify writes nothing: each slice says `done`. With the Core's difference empty and no claim of kind `expectation`, the `specified` gate needs no human and `deltafuse next` goes on to Decompose (a moved specification sends the Change through its Human Gate; an expectation is shown to the human, who accepts that the requirements stand).
  4. Decompose creates bugfix task.
  5. Declare writes the Red oracle (what must become true); records Red evidence.
  6. Implement fixes code; records Green evidence; `done` runs the whole suite.
  7. Verify checks convergence and archives package.

### 2. Specification Bug
- **Definition**: Existing specification is incomplete, ambiguous, or incorrect.
- **Workflow**: Standard 7-step Change with `spec-delta.md` modifying `docs/spec/**` through Human Gate.

### 3. Not a Bug
- **Definition**: Reported behavior matches accepted specification and product intent.
- **Workflow**: Intake -> Analyze (Decision: Rejected / Closed) -> Verify / Archive with explanatory evidence.

---

## Bootstrap Profile

When initializing a new product repository:
1. `.deltafuse/config.yaml` starts with `project.baseline: draft`.
2. Initial capability catalog `docs/spec/_capabilities.yaml` is drafted.
3. Foundational architecture decisions and global policies are resolved in `docs/decisions/**` (with `change: null`).
4. Core baseline specification is authored in `docs/spec/**`.
5. Once baseline is approved by human maintainer, `project.baseline` transitions to `accepted`.
6. Subsequent modifications must proceed exclusively through DeltaFuse Changes.

---

## Completion Criteria

A DeltaFuse Change is considered complete when:
- All claims (`CR-*`) are traced to passing tests and accepted specification.
- Every live task is `implemented` or `verified` (Verify marks the implemented ones `verified`); `cancelled` and `superseded` tasks stay as they are.
- Every live task's Red and Green evidence and the whole suite's record on the final tree (`evidence/suite/`) are recorded and valid.
- Package is archived in `docs/archive/changes/<change-id>/`.
