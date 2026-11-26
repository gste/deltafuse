# State Machine Specification

[**English**](state-machine.md) | [Русский](state-machine.ru.md)

Since 3.4 no Change, slice or task stores a status. A Change's state is **folded** from its own journal (`docs/changes/<dir>/receipts.jsonl`) and the facts on disk; one table of gates (`src/deltafuse/core/gates.py`) defines what each gate requires. The first requirement that does not hold answers both questions - what is next and whose it is (`deltafuse next`), and whether the gate may be recorded (`deltafuse done`).

---

## Gates and requirements

The lifecycle `Intake -> Analyze -> Specify -> Decompose -> Declare -> Implement -> Verify` closes seven gates in order: `intake`, `analyzed`, `specified`, `decomposed`, `declared`, `implemented`, `converged`. A gate is an ordered list of requirements; the common prefix `open.*` is asked first. Each requirement has an owner:

- `worker` - the Worker's work: `missing` (not done yet) or `errors` (something on disk is wrong);
- `human` - only the human answers it: `next` halts (`decision`, `spec`, `plan`, `blocked`) and offers the `deltafuse decide` and `deltafuse return` commands;
- `core` - the Core does it when it records the gate (coverage, the trace warnings).

Intake, Decompose, each slice of Specify and Verify are open steps: only the Worker knows it wrote the last claim, task or requirement, or found nothing wrong. Their requirement is a *bit* - a `done` record of the step (and the slice) - and it stands after the facts of its gate, so the facts are named first. While a return of the human stands on a gate, `<gate>.changed` refuses the same subject as the human returned (3.4 П5). A unit requirement (capability, slice, task) holds when it holds for every unit; the first one that does not is named, tasks in `depends_on` order.

The table below is generated from the code (a test keeps it equal to `render_table_markdown()`).

<!-- generated: gate table -->
**Prefix `open.*`** (every gate)

| id | owner | unit | fact |
|---|---|---|---|
| `open.pin` | human | - | the lock pins this Core |
| `open.legacy` | human | - | no 3.3 journals |
| `open.chain` | human | - | the Change's journal is intact |
| `open.change` | human | - | change.yaml reads, with a valid id |
| `open.tests` | human | - | `workflow.tests` can build this route's runs |
| `open.issues` | human | - | no issue of the Worker the human has not answered |
| `open.package` | worker | - | Worker files are their last record's bytes |
| `open.decisions` | human | - | no proposed Decision of this Change |
| `open.decisions_recorded` | human | - | every decided Decision has its `decide` record |

**`intake`** (step intake)

| id | owner | unit | fact |
|---|---|---|---|
| `intake.request` | worker | - | request.md holds claims |
| `intake.changed` | worker | - | the claims differ from what the human returned |
| `intake.done` | worker | - | `done` of Intake (bit) |
| `intake.phase` | worker | - | the intake step changed only what it writes |
| `intake.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`analyzed`** (step analyze)

| id | owner | unit | fact |
|---|---|---|---|
| `analyzed.routing` | worker | - | routing.yaml |
| `analyzed.slices` | worker | capability | a slice per primary capability |
| `analyzed.draft_code` | worker | - | no draft capability over code |
| `analyzed.changed` | worker | - | routing and slices differ from what the human returned |
| `analyzed.coverage` | core | - | coverage derives |
| `analyzed.phase` | worker | - | the analyze step changed only what it writes |
| `analyzed.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`specified`** (step specify)

| id | owner | unit | fact |
|---|---|---|---|
| `specified.slice` | worker | slice | `done` of each slice's Specify (bit) |
| `specified.delta` | worker | - | the spec delta passes the machine checks |
| `specified.changed` | worker | - | the difference and the prose differ from what the human returned |
| `specified.verdict` | human | - | with a difference, or an expectation and none: the human accepted this specification |
| `specified.drafts` | human | - | the routed capabilities are active |
| `specified.phase` | worker | - | the specify step changed only what it writes |
| `specified.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`decomposed`** (step decompose)

| id | owner | unit | fact |
|---|---|---|---|
| `decomposed.tasks` | worker | - | a task for every slice |
| `decomposed.delta` | worker | - | every section the Change adds or modifies has a live `changes` task |
| `decomposed.spec` | worker | - | the accepted specification stands |
| `decomposed.bounds` | worker | - | the tasks' paths inside their slices' bounds |
| `decomposed.ownership` | worker | - | the tasks' paths in the primary capabilities' code |
| `decomposed.changed` | worker | - | the write set differs from what the human returned |
| `decomposed.done` | worker | - | `done` of Decompose (bit) |
| `decomposed.plan` | human | - | the human accepted this write set (`plan` in workflow.human_gates, or a task names a test the Change found) |
| `decomposed.baseline` | core | - | the suite on the gate's tree, nothing unexpected |
| `decomposed.phase` | worker | - | the decompose step changed only what it writes |
| `decomposed.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`declared`** (step declare)

| id | owner | unit | fact |
|---|---|---|---|
| `declared.live` | human | - | a live task |
| `declared.contradiction` | human | task | no already-green Red against a delta |
| `declared.red` | worker | task | an authentic Red per task |
| `declared.changed` | worker | task | a returned task's oracle differs from what the human returned |
| `declared.spec` | worker | - | the accepted specification stands |
| `declared.phase` | worker | - | the declare step changed only what it writes |
| `declared.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`implemented`** (step implement)

| id | owner | unit | fact |
|---|---|---|---|
| `implemented.green` | worker | task | an authentic Green per task |
| `implemented.preserves` | worker | task | a `preserves` task changed the product, the tests stand |
| `implemented.changed` | worker | task | a returned task's product files differ from what the human returned |
| `implemented.spec` | worker | - | the accepted specification stands |
| `implemented.suite` | core | - | the suite on the current tree passes; every frozen test passed; the tests the Change found stand |
| `implemented.coverage` | core | - | coverage.yaml with the evidence summary |
| `implemented.phase` | worker | - | the implement step changed only what it writes |
| `implemented.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`converged`** (step verify)

| id | owner | unit | fact |
|---|---|---|---|
| `converged.done` | worker | - | `done` of Verify: the Worker read the Core's summary (bit) |
| `converged.drafts` | human | - | no draft capability |
| `converged.spec` | worker | - | the accepted specification stands |
| `converged.suite` | core | - | the suite on the gate's tree passes; the tests the Change found stand |
| `converged.trace` | core | - | the trace warnings are written |
| `converged.phase` | worker | - | the verify step changed only what it writes |
| `converged.scope` | worker | - | every changed path is in a write set of this diff, or allowed |
<!-- /generated -->

## Records and the fold

A Change journal holds, in `seq` order:

| `kind` | Written by | What it says |
|---|---|---|
| `gate` | `done`; the human's acceptance (`decide --spec accepted`, `--plan accepted`) | the gate is recorded: the requirements it held, the declaring copies, the manifest `tree` |
| `done` | `done` | a step's bit (`step`, `unit` for a Specify slice) |
| `decide` | `decide`, `return` | the human's verdict: `subject` (`request`, `routing`, `spec`, `plan`, `task:<ID>`, `decision:<DEC>`, `issue:<seq>`, `change`), `decision` (`accepted`, `returned`, `cancelled`, `dismissed`, `closed`, `rejected` for a Decision), `note`, `was` (the subject's digest as the human saw it) and `who`; a return's `void_from: <gate>` drops every later gate record, bit and the verdicts standing on them |
| `issue` | `issue` | the Worker's problem (`step`, `task`, `note`, `digest`); open until the next verdict of the human |
| `write`, `capability` | the Artifact Writer, `capability propose` | the bytes they wrote |
| `archive` | `done` after `converged`; `decide --close` | the Change is closed: `dest`, `reason`, the intake sources moved |

The fold reads them once, under the chain check: the current gate is the first after the last one recorded; a gate recorded out of turn is a chain error. Which verdicts void what:

| Verdict | `void_from` |
|---|---|
| `return --to intake` | `intake` |
| `return --to analyze` | `analyzed` (the acceptance goes with it) |
| `return --to specify` | `specified` (each slice is specified again; Specify needs the human's verdict) |
| `return --to decompose` | `decomposed` |
| `return --to declare [--task <id>]` | `declared` (the task's product files back as the gate found them; its Red taken before does not count) |
| `return --to implement [--task <id>]` | `implemented` (the task's Green taken before does not count) |
| `--task <id> --status cancelled`, `--decision`, `--spec`/`--plan --status accepted`, `--dismiss` | - |
| `--close --status rejected\|duplicate\|superseded\|not-reproduced` | the Change is closed and moved to the archive |

A task's state is computed, never set: `cancelled` (the human's standing verdict), `superseded` (an already-green Red on a task with `requirement_delta: none`), `implemented` (a passed Green the Core ran; the whole suite is judged per tree at the gates, not per task), `declared` (an authentic Red), `pending` otherwise. A slice is specified when its Specify bit stands.

## Closing

After `converged` is recorded, `done` closes the Change: the `archive` record goes into its journal, then the directory is renamed to `docs/archive/changes/<id>/` (an archive of an earlier Core keeps its `<date>-<id>` name; the id is read from change.yaml) and its intake sources move to `docs/archive/intake/`. An interrupted rename leaves the record; `next` names the Change and `done` finishes the move. The human closes a Change that will not converge with `deltafuse decide <change-dir> --close --status <status> --note "<why>"` (`rejected`, `superseded` before `converged`; `duplicate` before `specified`; `not-reproduced` with its proof).

---

## Decision Lifecycle

Decisions are recorded in `docs/decisions/DEC-NNNN-*.md` (bound to a Change via `change: CHG-NNN`, or at repository level with `change: null`). A Decision keeps its status: it is repository policy, not a stage of a Change.

```mermaid
stateDiagram-v2
    [*] --> proposed: create DEC-NNNN
    proposed --> accepted: human gate approval
    proposed --> rejected: human gate rejection
    accepted --> superseded: newer decision accepted
    rejected --> [*]
    superseded --> [*]
```

- **AI may only draft** decisions in `status: proposed`.
- **Only a human** may move a decision to `accepted` or `rejected` (`deltafuse decide --decision`).
- An accepted decision becomes repository policy; its rationale cannot be silently revoked without a new superseding Decision.

---

## Evidence Phases

| Phase | Required Path | Scope | Task ID Requirement |
|---|---|---|---|
| `red` | `evidence/red/<task-id>.yaml` | Task test fails on unmodified production code. | Required (`task: TASK-NNN`) |
| `green` | `evidence/green/<task-id>.yaml` | Task test passes on updated production code. | Required (`task: TASK-NNN`) |
| `suite` | `evidence/suite/<16 hex of tree.code>.yaml` | The whole suite on one code tree, run by the Core (`done` at `decomposed`, `implemented` and `converged`, or `--phase suite` on request). It keeps the failures that frozen Reds of tasks without a Green explain (`expected`) apart from the rest (`unexpected`). | None (one record per tree) |

---

## Versioning Invariants

1. **Schema Version Compatibility**: `change.yaml` and `_capabilities.yaml` carry an explicit `schema_version: 3`, `evidence/*.yaml` `schema_version: 4` (3.4: the Core's runs; schema 4 only). Change-nested artifacts (`tasks/*.md`, `slices/*.md`, `decisions/DEC-*.md`, `routing.yaml`, `coverage.yaml`) inherit the schema version of their parent Change and are validated fail-closed through the Change contract (V3-FIX-013); unknown top-level keys on `routing.yaml`/`coverage.yaml` are ignored.
2. **Deterministic Locking**: The `.deltafuse/lock.yaml` file stamps the exact framework version, source URI, content hash, and `workflow.auto_accept_decisions`. If `config.yaml` version or source mismatches `lock.yaml`, or the running Core is not the one the lock pins, `next` halts (`open.pin`), and `done`, `evidence` and `new` refuse (`decide` does not, so the human can still close a Change before upgrading). `auto_accept_decisions: true` does not bypass Human Gate on proposed Decisions.
