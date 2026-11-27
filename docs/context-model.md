# Context Slicing Model

[**English**](context-model.md) | [Русский](context-model.ru.md)

DeltaFuse solves the problem of context degradation (hallucinations, loss of attention, silent contract violations) by strictly partitioning requirements and code into bounded, autonomous slices.

---

## Core Problem: Context Saturation

Large AI context windows do not solve the problem of reasoning quality:
- Loading the entire codebase and all requirements into an agent prompt leads to loss of focus, skipped edge cases, and hallucinations;
- Unbounded changes inevitably introduce latent side effects;
- Lack of strict boundary contracts makes verification non-reproducible.

DeltaFuse addresses this by mandating that:
1. **Product domains are separate from artifact layers**;
2. Changes are routed through a finite **Capability Catalog**;
3. Each task executes within a strictly bounded **Context Budget** (`max_tokens: 64000`, `max_files: 24`).

---

## Domain and Capability Taxonomy

- **Domain** — top-level business area of the system (e.g., `identity`, `billing`, `analytics`);
- **Capability** — autonomous, verifiable business function owned by a single domain;
- **Policy** — cross-cutting rules or standards affecting multiple capabilities (e.g., `policy.security`, `policy.audit`);
- **Integration Boundary** — contractual interface with external systems;
- **Actor** — external user or system interacting with a capability;
- **Entity** — domain entity owned by a capability.

---

## Product Capability Catalog (`docs/spec/_capabilities.yaml`)

The accepted capability catalog serves as the authoritative normative source for routing:

```yaml
schema_version: 3

domains:
  identity:
    summary: User account management and access control
    responsibility: Manages all aspects of user identity, credentials, and access tokens.
    capabilities:
      authentication:
        summary: Credential validation and primary access token issuance
        type: business
        status: active
        responsibility: Validates user identity and issues initial tokens.
        excludes:
          - Session revocation and lifecycle management
          - Role and permission assignments
        actors:
          - anonymous-user
          - registered-user
        entities:
          - credentials
          - authentication-attempt
        events:
          - authentication-succeeded
          - authentication-failed
        spec:
          - docs/spec/identity/authentication.md
        policies:
          - policy.security
        code_roots:
          - src/identity/auth
        test_roots:
          - tests/identity/auth
        depends_on:
          - identity.session-management
      session-management:
        summary: Session management, token renewal, and sign-out handling
        type: business
        status: active
        responsibility: Tracks active sessions, handles refresh tokens, and enforces timeout policies.
        excludes:
          - Password hashing and credential storage
        entities:
          - session
          - access-token
          - refresh-token
        events:
          - session-created
          - session-refreshed
          - session-expired
        spec:
          - docs/spec/identity/session.md
        policies:
          - policy.security
        code_roots:
          - src/identity/session
        test_roots:
          - tests/identity/session
        depends_on: []

policies:
  policy.security:
    summary: Security baseline and encryption standards
    spec:
      - docs/spec/policies/security.md
    applies_to:
      - identity.*
```

### Controlled Open-World Assumption
The catalog is considered complete relative to the **currently accepted specification**, but open relative to future requirements:
- If an incoming claim maps to a single known capability, it is assigned directly (`matched`).
- If an incoming claim maps to multiple capabilities, it is marked `ambiguous` and resolved via a Decision.
- If an incoming claim maps to no existing capability, a `capability-gap` is raised requiring catalog extension (`catalog delta`) approved by a human (Human Gate).

### Capability Invariants
Each capability must strictly specify:
1. Exact specification files (`spec`);
2. Code roots and test suites implementing it (`code_roots`, `test_roots`);
3. Dependent capabilities and applicable policies (`depends_on`, `policies`).

A `code_roots` entry is a directory prefix: `src/ratelimit`, `src/ratelimit/` and `src/ratelimit/**` all own the whole tree below it. `dir/*` owns only the files lying directly in `dir`, not its subdirectories, so a directory whose subdirectories belong to another capability can still give its own files an owner (`markdown/*` beside `markdown/extensions/`). Active capabilities' roots must not overlap: `dir/*` overlaps the same `dir/*` and a tree root that is `dir` or one of its ancestors, not `dir/sub/`. A draft whose `dir/*` root holds a file directly in `dir` stops a Change at `analyzed`, as for any inherited code.

---

## Change Slicing

### Two-Pass Analysis
1. **Pass A: Routing**
   - Inputs: strictly `request.md` and `_capabilities.yaml`.
   - Action: route every claim (`CR-*`) once to the capability that owns it.
   - Output: `routing.yaml`.
2. **Pass B: Slice Analysis**
   - Inputs: claims belonging to **one** capability slice, targeted specification modules, accepted decisions.
   - Action: bound the slice's scope, detect contradictions, formulate questions.
   - Output: `slices/<capability>.md` - the group of the claims routed to that capability, which the Core computes; the Worker writes its prose. Two primary capabilities produce two slices.

### Slicing Invariants
1. **One Slice = One Primary Capability**: a slice is named by its capability (`slices/billing.fees.md`, a task's `slice: billing.fees`) and cannot span two; a capability is not split into several slices.
2. **Independent Verifiability**: each slice can be specified, implemented, and tested independently of other non-dependent slices.
3. **Claim Exhaustiveness**: every claim `CR-*` is routed exactly once - the Writer refuses a routing that leaves one out - so it belongs to exactly one slice.

---

## Context Budgets and Contracts

Each lifecycle step operates under a strict Context Contract defining what an agent MUST, MAY, and MUST NOT read:

| Step | Allowed Read Scope (Context In) | Forbidden Read Scope | Primary Output Artifact |
|---|---|---|---|
| **Intake** | Raw input, issue description, logs, review comments. | `docs/spec/**`, repository source code. | `request.md` |
| **Route & Analyze** | `request.md`, `_capabilities.yaml`, targeted spec modules for selected slice, accepted decisions. | Entire codebase, unrelated specification modules. | `routing.yaml`, `slices/**`, `coverage.yaml` (optional `analysis.md`) |
| **Specify** | Named slice, `spec_refs` from `next`, accepted decisions, and `analysis.md` when present. Not the whole `docs/spec/**` tree. | Product source code, unrelated spec modules. | `spec-delta.md`, updated files in that slice's `spec_refs` |
| **Decompose** | Updated spec modules, slice definition, target test suite paths. | Full codebase. | `tasks/TASK-NNN-*.md` |
| **Declare** | Single `TASK-NNN.md`, test suite file, public interface signatures. | Implementation code under test. | Executable failing test, `evidence/red/<task-id>.yaml` |
| **Implement** | Single `TASK-NNN.md`, Red evidence, target test, target implementation file. | Unrelated modules and packages. | Passing code, `evidence/green/<task-id>.yaml` (the Core runs the whole suite: `evidence/suite/`) |
| **Verify** | `change.yaml`, `request.md`, `routing.yaml`, `slices/**`, `tasks/**`, `coverage.yaml`, test suite results. | Arbitrary refactoring of code. | `done`, or an issue (`deltafuse issue`) for what is wrong; the Core closes the Change and moves it to the archive |

### Strict Enforcement
- A task's budget is the product's `context` budget in `.deltafuse/config.yaml` (`max_tokens` / `max_files`, typically 64000/24), set by the human; a task holds none of its own. The Writer refuses a task whose unique `spec_refs` plus `allowed_paths` exceed it. A `spec_ref` with an anchor (`docs/spec/cap.md#REQ-CAP-013`) counts what the task reads of that module: its preamble and the anchored requirement's section, up to the next heading of the same level. A `spec_ref` without an anchor, an anchor the module has no heading for, or a module the task also lists in `allowed_paths` counts the whole file. Tokens are counted by `POST /tokenize` when `DELTAFUSE_TOKENIZE_URL` is set, otherwise estimated as UTF-8 bytes / 3.75 (heuristic `a04-01`, calibrated against nine tokenizer families: median per-file error within ±10 % for each). The estimate is not an upper bound; the budget is an orientation for the size of a unit of work. Chat completions are not used to count tokens.
- **The counting mode is recorded, never assumed.** `count_tokens` returns the mode (`endpoint` / `heuristic`) alongside the number (`token_count_receipt` adds the tokenizer configuration; since 3.4 no lifecycle command journals it), and a run that counted nothing reports `unknown` rather than the configured mode. Setting `DELTAFUSE_TOKENIZER_REQUIRED` makes a measured count mandatory: an absent or unresponsive endpoint raises `TokenizerUnavailableError` instead of falling back to the heuristic. A qualification campaign sets it, because two machines that silently disagree on the counting mode produce budget verdicts that cannot be compared.
- `PHASE_CONTRACTS` in `src/deltafuse/core/context.py` bound the tasks: `allowed_paths` must match Declare/Implement write globs. What each step changed is judged at its gate by the manifests (`<gate>.phase`, 3.4 П2): Declare its tests and the stubs its tasks declare (a compiled language cannot compile a test against a symbol that does not exist yet), Implement the Change's write set, Verify no product code. Runtime tool sandboxing of agent reads remains the host IDE/CLI; the FSM does not intercept live file opens.
- **Where a `code`-route Change keeps code: `workflow.code_roots`.** Declare, Implement and Verify read and write `src/**` and `tests/**` unless `.deltafuse/config.yaml` sets `workflow.code_roots`; then those two globs are replaced by the configured ones everywhere they bound a Change: the phase contracts (`allowed_read`/`allowed_write` and `deltafuse next`'s envelope), task `allowed_paths` at the `decomposed` gate, the bound of a slice that names no target paths, the reachable-Green check, and the leash's orphan-product rule. A module keeps code and tests under one glob - Declare and Implement differ by tasks and `allowed_paths`, not by globs. `docs/spec/**`, the ops globs and the `docs`/`ops` routes do not change. A multi-module Maven product:

  ```yaml
  workflow:
    code_roots: [audit-service/src/**, document-service/src/**]
  ```

  Do not widen the default to `**/src/**`: it would open every nested `src` (vendored code, examples).
- **One layout of the product (`src/deltafuse/core/product_layout.py`).** The code roots above, what a test is, and what is excluded are defined once and asked by the Red oracle freeze, the stale-evidence hash (`base_revision`) and the budget's globs. A file is on the test side by its directory (`tests`, `test`, `__tests__`, a `src/<set>/` source set whose name says test) or by its name (`test_x.py`, `x_test.py`, `conftest.py`, `CalcTest.java`, `CalcIT.kt`, `x.test.ts`, `x_test.go`), wherever it lives - the rule does not depend on the code roots. Excluded everywhere: version control, `.deltafuse/**`, interpreter and tool caches, virtual environments, `node_modules`, a `target/` beside a `pom.xml` and a `build/` beside a Gradle build file (a package merely named `build` or `target` is product code), and the Core's own records under `docs/changes/**`, `docs/archive/**`, `docs/intake/**`. `base_revision` hashes `docs/spec/**` and every file under the code roots, tests included; all content hashes ignore line endings, so a `core.autocrlf` checkout moves nothing.
- **The budget counts text, not UTF-8 bytes that happen to decode.** A file is read as UTF-8 (with or without a BOM) or UTF-16 with a BOM; any other text is decoded byte for byte, so a windows-1251 source counts like the same text in UTF-8. A file with NUL bytes is binary and counts only its decodable part.
- Exceeding the context budget is treated as a design defect requiring finer decomposition.
- `deltafuse next` selects one Analyze pass at a time (routing, then one capability slice, then coverage), and `analyzed` does not close without routing.yaml, slices covering every routing primary capability, and coverage.yaml. (`workflow.call_width` was retired in 3.3.6: nothing read it. An older config or lock that still carries it is accepted and ignored.)
- Change `route` (`code` default, `docs`, `ops`) selects Declare/Implement write globs. `docs`/`ops` stay outside `src/**` and `tests/**`; they do not skip Specify.
- Violating the context contract (e.g., an Implementer modifying specification, or Declare writing product code outside its tasks' `allowed_paths`) refuses the gate (`<gate>.phase`, `<gate>.scope`).
