# State Machine Specification

[**English**](state-machine.md) | [Русский](state-machine.ru.md)

This document formally defines the state machines for the primary DeltaFuse entities: **Change**, **Slice**, **Task**, **Decision**, and **Evidence**.

---

## Change Lifecycle State Machine

A Change is the complete lifecycle container for an atomic set of modifications to a product.

```mermaid
stateDiagram-v2
    [*] --> normalized: intake
    normalized --> analyzing: analyze
    analyzing --> blocked_on_decision: decision required
    blocked_on_decision --> analyzing: decision accepted/rejected
    analyzing --> analyzed: analysis complete
    
    analyzed --> specification_proposed: specify
    specification_proposed --> specified: human gate passed
    analyzed --> decomposed: implementation bug (spec unchanged)
    
    specified --> decomposed: decompose
    decomposed --> declaring: declare
    
    declaring --> declared: red evidence verified
    declared --> implementing: implement
    implementing --> implemented: green & regression evidence
    
    implemented --> verifying: verify
    verifying --> converged: all claims verified & traced
    converged --> archived: move to docs/archive/changes/<date>-<change-id>
    
    verifying --> analyzing: gap / drift detected
    implemented --> analyzing: the human reopens a spec-gap or tasks-missing
    
    normalized --> rejected: invalid / out of scope
    analyzing --> rejected: unfeasible
    normalized --> duplicate: duplicate of existing change
    analyzing --> duplicate: duplicate of existing change
    analyzing --> superseded: superseded by newer change
    analyzed --> rejected: the human rejects the change (e.g. after rejecting its spec)
    analyzed --> duplicate: duplicate of existing change
    analyzed --> superseded: superseded by newer change
    analyzing --> not_reproduced: defect unreproducible
    declaring --> not_reproduced: unable to reproduce red failure
    verifying --> not_reproduced: no-op / unreproduced closure
    
    archived --> [*]
    rejected --> [*]
    duplicate --> [*]
    superseded --> [*]
    not_reproduced --> [*]
```

### Complete Change Status Table

| Status | Description | Allowed Next Statuses | Transition Gate / Precondition |
|---|---|---|---|
| `normalized` | Initial normalized request in `CHG-NNN/request.md`. `intent` is set here (`deltafuse state <change-dir> --change --intent bugfix`); the gate that leaves this status records it together with a digest of `docs/spec/**`, and neither can be changed afterwards. | `analyzing`, `rejected`, `duplicate`, `superseded` | Request passes schema and format checks. |
| `analyzing` | Routing and slice analysis in progress. `deltafuse next` names one Analyze pass at a time; `analyzed` still needs routing+slices covering every routing primary capability+coverage. | `blocked-on-decision`, `analyzed`, `rejected`, `duplicate`, `superseded`, `not-reproduced` | Initial capability routing mapped. |
| `blocked-on-decision` | Blocked waiting for human decision on a `DEC-*` record. A proposed Decision bound to the Change stops every gate and the queue whatever the status; this status stands only while one exists. | `analyzing`, `rejected`, `superseded` | At least one blocking decision in `proposed`. |
| `analyzed` | Routing, deltas, and slices computed; coverage mapped. `deltafuse next` names one Specify slice (`spec_refs` only), then `close`. A bugfix goes to Decompose instead. | `specification-proposed`, `decomposed` (bugfix: spec unchanged; the `decomposed` gate proves the exact `spec_refs`, and refuses any other intent - the one the intake receipt recorded, not the one change.yaml holds now -, a `spec-delta.md` that adds, modifies or removes anything, or a `docs/spec/**` tree that differs from the one recorded at Intake), `rejected`, `duplicate`, `superseded` (the human's `decide --close`, e.g. after rejecting the specification) | Zero unaccepted blocking decisions. |
| `specification-proposed` | Changes to `docs/spec/**` drafted in `spec-delta.md`. Entered only when every machine check of the `specified` gate passes except the two that are the human's to settle when they accept - their receipt, and a capability this Change routes into that is still a `draft`; otherwise `deltafuse state` refuses and returns the errors to the Worker. | `specified` | Human approval of specification delta. |
| `specified` | Normative specification updated (or proven unchanged for bugs). The acceptance receipt records a digest of the text of every section the spec delta and the slices cite; every later gate refuses while one of them differs from the disk. | `decomposed`; `analyzed` when the human rejects the accepted specification (`decide --spec --status rejected`, from any status up to `verifying`); `rejected`, `superseded` | Live `docs/spec/**` files and a valid `_capabilities.yaml` exist, or unchanged spec is proven by exact existing `spec_refs`; `spec-delta.md` added/modified files must stay in slice `spec_refs`. `spec-delta.md` is not sufficient alone. |
| `decomposed` | Slices broken down into atomic dependency-ordered tasks. | `declaring` | All tasks validated against `task.schema.yaml`. |
| `declaring` | Preparing the declared Red oracle for tasks. `docs`/`ops` use a file or schema oracle, not product pytest. | `declared`, `not-reproduced` | The declared oracle fails for the expected public reason, proves unreproducible, or records `already-green` when the public oracle already passes. On `route: code` an `already-green` Red cannot carry `implemented`, so it stops the task: a task with `requirement_delta: none` is already met by the work around it and the Worker closes it as `superseded` (`deltafuse state --task <id> --status superseded`, which the Core allows only then; its test stays as regression); a task that promises a requirement delta halts for the human, who cancels it or has it declared again. A Change whose every requirement is already met still closes on the no-op path. Private `_` access is rejected on `route: code`. |
| `declared` | Verified Red evidence recorded for all tasks. | `implementing` | Human review of Red evidence if required. |
| `implementing` | Authoring minimal compliant change to turn the oracle green. | `implemented` | `code`: tests pass with Green and Regression, and the Red they answer actually failed - a Green answering an `already-green` Red proves no delta and does not close this gate. `docs`/`ops`: allowed files exist; no `src/**`. |
| `implemented` | All tasks implemented and verified locally. | `verifying` | `code` requires Green and Regression; `docs`/`ops` require Green (file/schema). |
| `verifying` | End-to-end traceability and convergence check. | `converged`, `analyzing`, `analyzed`, `declared` (a task blocked after the `implemented` gate is reopened), `not-reproduced`, `rejected`, `superseded` | All claims mapped to green tests and spec (or no-op closure). |
| `converged` | Convergence proven; package ready for archiving. | `archived` | Verification evidence recorded; tasks are `implemented`, `verified`, `cancelled`, or `superseded`; spec-delta still matches `docs/spec/**` and is the one the human accepted (`decide --spec` receipt on its current bytes; only a bugfix with the spec unchanged has none). Archive is not a spec merge. |
| `archived` | Moved to `docs/archive/changes/<date>-<change-id>`. | *Terminal* | Directory moved to archive root. |
| `rejected` | Rejected as unfeasible or out of scope. | *Terminal* | The human's verdict with its rationale (`--note`). |
| `duplicate` | Identified as duplicate of another Change. | *Terminal* | The human's verdict; the note names the primary `CHG-*`. |
| `not-reproduced` | Defect not reproduced during analysis, declaring, or verification. | *Terminal* | The human's verdict with the diagnosis; from Declare a Red record with `result: not-reproduced` or `already-green`, from Verify `- Outcome: not-reproduced` in `verification.md`. |
| `superseded` | Superseded by a newer or broader Change. | *Terminal* | The human's verdict; the note names the superseding `CHG-*`. |

These four terminal statuses are written only by `deltafuse decide <change-dir> --close --status <status> --note "<why>"` (Human Gate password when set). `rejected` and `superseded` close a Change from any status before `converged`; `duplicate` from `normalized`, `analyzing` and `analyzed`; `not-reproduced` from Analyze, from Declare and Implement (a Red record with `result: not-reproduced` or `already-green`) and from Verify. When every task of a Change is `superseded` or `cancelled`, nothing is left to implement: `deltafuse next` halts and names the close command. It records one `decide` record in the Change's `receipts.jsonl`, naming `change.yaml` as written; a terminal status written by hand halts `deltafuse next`, does not archive, and keeps the Change active for the `init --force` guard.

No command writes `declaring`, `implementing` or `verifying` to a Change: the Worker's work in those phases is recorded on its tasks. `deltafuse advance` closes the next gate from the resting status and steps over the in-flight one — `decomposed` → `declared`, `declared` → `implemented`, `implemented` → `converged` — and the receipt records that step. A Change may still hold an in-flight status one legal step past its last receipt. Any other status the journal does not back - `converged`, `archived`, `blocked-on-decision` with no proposed Decision, a status rewound by hand - halts `deltafuse next` and every Core command; an interrupted `advance` is finished only by `advance` of the same gate.

The human's `decide` can send a Change back, each with a `decide` record (its `rewind`) the chain of the Change's `receipts.jsonl` replays: `--gap` to `analyzing`, `--spec --status rejected` after acceptance to `analyzed`, `--task <id> --status reopened` after the `implemented` gate to `declared`. The latest verdict on an artifact is the one that counts: an acceptance followed by a reopen or a rejection is void even if the file's bytes are put back.

The `declaring` and `implemented` gates check every task that is not `cancelled` or `superseded`: each must be at the gate's status with its own evidence. A closed task is asked for what closed it: `cancelled` for the human's `decide --task` verdict, `superseded` for the `deltafuse state` receipt and an already-green Red on a task with `requirement_delta: none`; a status set by hand stops the gates and the queue. Green and regression evidence are stamped with the tree of `docs/spec/**` and the product's code roots (`workflow.code_roots`, else `src/**` and `tests/**`), tests included; a later task that changes it makes an earlier task's evidence stale, and `deltafuse next` sends the Worker to re-run that task's evidence on the current tree before the gate can close.

---

## Slice Lifecycle State Machine

A Slice is an autonomous, independently verifiable capability slice within a Change. The Core
keeps two statuses for it and one transition:

```mermaid
stateDiagram-v2
    [*] --> draft: analyze (Artifact Writer)
    draft --> specified: deltafuse state --slice <id> --status specified
    specified --> draft: decide --gap / decide --spec --status rejected
```

### Slice Statuses

| Status | Description | Allowed Next Statuses |
|---|---|---|
| `draft` | Written by Analyze. Specify takes the slices in `draft` one at a time. | `specified` (`deltafuse state <change-dir> --slice <id> --status specified`) |
| `specified` | Specify wrote this slice's part of the specification; `deltafuse next` no longer names it. | `draft` - only by the human's `decide`: a reopened Verify gap or a rejected accepted specification returns every slice of the Change to `draft` |

The slice schema still admits `analyzing`, `blocked`, `analyzed`, `decomposed` and `verified`, and
Specify reads `decomposed` and `verified` as already specified, but no Core command writes them:
what happens to a slice after Specify is recorded on its tasks and on the Change.

---

## Task Lifecycle State Machine

A Task is an atomic, independently verifiable work unit owned by a specific Slice.

```mermaid
stateDiagram-v2
    [*] --> pending: decompose
    pending --> declaring: declare
    pending --> declared: red evidence verified
    declaring --> declared: red evidence verified
    declared --> implementing: implement
    implementing --> implemented: green evidence verified
    implemented --> verified: verify
    
    pending --> blocked: declared oracle wrong (after Green)
    declaring --> blocked: declared oracle wrong (after Green)
    declared --> blocked: declared oracle wrong (after Green)
    implementing --> blocked: declared oracle wrong (after Green)
    implemented --> blocked: declared oracle wrong (after Green)
    blocked --> cancelled: the human cancels
    blocked --> pending: the human reopens
    pending --> cancelled: the human cancels
    pending --> superseded: task replaced
    
    verified --> [*]
    cancelled --> [*]
    superseded --> [*]
```

### Task Statuses

| Status | Description | Allowed Next Statuses | Gate / Precondition |
|---|---|---|---|
| `pending` | Task defined in `tasks/TASK-NNN.md`. | `declaring`, `declared`, `blocked`, `cancelled`, `superseded` | Task matches `task.schema.yaml`. |
| `declaring` | Test target being written. | `declared`, `blocked` | Test runs and fails for expected reason. |
| `declared` | Verified Red evidence recorded. | `implementing`, `blocked` | Evidence file in `evidence/red/<task-id>.yaml`. |
| `implementing` | Implementation code being authored. | `implemented`, `blocked` | Tests pass; regression suite passes. |
| `implemented` | Green & regression evidence recorded. | `verified`, `blocked` | Evidence in `evidence/green/` & `regression/`. |
| `verified` | Cross-layer convergence confirmed by verifier. | *Terminal* | End-to-end verification step completes. |
| `blocked` | The declared oracle proved wrong; the run halts for the human. Reachable from `pending` (once its Red is recorded), `declaring`, `declared`, `implementing` or `implemented`. | `cancelled`, `pending` (the human only) | The Worker may set it (`deltafuse state <change-dir> --task <id> --status blocked`) only after the Core recorded Green against the oracle Red froze, with those tests unchanged; blocking reason documented. The human reopens with `deltafuse decide <change-dir> --task <id> --status reopened [--note "<why>"]`: the task's evidence moves to `reopened/<task>.<n>/`, its product files return to the copies the `declaring` gate took, the human's `decide` record `reopened` is written to the Change's `receipts.jsonl`, and that task alone may be declared again while its Change is `declared` or `implementing`. |
| `cancelled` | Task cancelled during Change lifecycle - the human's decision, never the Worker's: `deltafuse decide <change-dir> --task <id> --status cancelled` (Human Gate password when set; recorded as a `decide` record of the Change). `deltafuse state` refuses it. | *Terminal* | Cancellation rationale documented. |
| `superseded` | Task replaced by finer-grained tasks. | *Terminal* | Superseding task IDs documented. |

---

## Decision Lifecycle State Machine

Decisions are recorded in `docs/decisions/DEC-NNNN-*.md` (decisions may be bound to a Change via `change: CHG-NNN`, or created at repository/Bootstrap level with `change: null`):

```mermaid
stateDiagram-v2
    [*] --> proposed: create DEC-NNNN
    proposed --> accepted: human gate approval
    proposed --> rejected: human gate rejection
    accepted --> superseded: newer decision accepted
    rejected --> [*]
    superseded --> [*]
```

### Decision Invariants
- **AI may only draft** decisions in `status: proposed`.
- **Only a human** may transition a decision to `accepted` or `rejected`.
- An accepted decision becomes repository policy; its rationale cannot be silently revoked without a new superseding Decision.

---

## Evidence Lifecycle State Machine

Evidence is the machine-verifiable proof of behavior recorded at each critical stage:

```mermaid
stateDiagram-v2
    [*] --> red: declare fails on unchanged code
    red --> green: implement succeeds on new code
    green --> regression: full regression suite passes
    regression --> verification: change-level verification passes
    verification --> [*]
```

### Evidence Phases and Locations

| Phase | Required Path | Scope | Task ID Requirement |
|---|---|---|---|
| `red` | `evidence/red/<task-id>.yaml` | Task test fails on unmodified production code. | Required (`task: TASK-NNN`) |
| `green` | `evidence/green/<task-id>.yaml` | Task test passes on updated production code. | Required (`task: TASK-NNN`) |
| `regression` | `evidence/regression/<task-id>.yaml` | Full domain regression suite passes without regression failures. | Required (`task: TASK-NNN`) |
| `verification` | `evidence/verification/run.yaml` | End-to-end Change verification run confirms all claims and deltas. | Optional / Null (`task: null`) |

---

## Versioning Invariants

1. **Schema Version Compatibility**: `change.yaml`, `_capabilities.yaml`, and `evidence/*.yaml` carry an explicit `schema_version: 3`. Change-nested artifacts (`tasks/*.md`, `slices/*.md`, `decisions/DEC-*.md`, `routing.yaml`, `coverage.yaml`) inherit the schema version of their parent Change and are validated fail-closed through the Change contract (V3-FIX-013); unknown top-level keys on `routing.yaml`/`coverage.yaml` are ignored.
2. **Deterministic Locking**: The `.deltafuse/lock.yaml` file stamps the exact framework version, source URI, content hash, and `workflow.auto_accept_decisions`. Products cannot proceed through gates if `config.yaml` version or source mismatches `lock.yaml`, or if the running Core is not the one the lock pins: every gate, `advance`, `state`, `evidence`, `coverage` and `next` refuse (`decide` does not, so the human can still close a Change before upgrading). `auto_accept_decisions: true` does not bypass Human Gate on proposed Decisions.
