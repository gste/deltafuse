# Integrating DeltaFuse

[**English**](using.md) | [Русский](using.ru.md)

DeltaFuse is installed as a versioned external framework. The product repository stores product state and a thin integration layer, but never a copy of canonical process documentation.

## Install

> **DF3-005**: two supported channels — nested source checkout (`vendor/deltafuse`) or a wheel. The wheel ships the immutable runtime asset bundle (schemas, templates, skills) and needs no source checkout. Scaffold new Changes with `deltafuse new --title "<title>" --route code|docs|ops` (the Core gives the id) — it never closes Intake. Upgrades fail closed while active Changes exist; evidence stamps are never re-signed.
>
> **3.4 П6**: `deltafuse check <product-root>` judges, after a merge, what the closed Changes pinned (accepted sections, frozen tests, the requirements they guard, one directory per id) and runs the whole suite; `init` installs `.github/workflows/deltafuse-check.yml` beside the leash workflow (a product file: add the JDK and Maven of a JVM product there). An existing `deltafuse-leash.yml` is not touched: its `Product tests` step can go once `check` runs.

From a trusted DeltaFuse checkout or package:

```powershell
./scripts/init.ps1 -TargetDir C:\path\to\product
```

```bash
bash ./scripts/init.sh /path/to/product
```

The installer creates the following product structure without overwriting existing files by default:

```text
.deltafuse/config.yaml
.deltafuse/lock.yaml
docs/intake/
docs/changes/
docs/spec/
docs/decisions/
docs/archive/intake/
docs/archive/changes/
```

It also installs adapter skills in `.agents/skills/`, `.cursor/skills/`, and `.gemini/skills/`. `adapters.mode` is `auto` (default), `link`, or `copy`.

### Host instructions

`AGENTS.md` and `AGENTS.override.md` are host-owned optional integration surfaces. DeltaFuse never creates or changes either by default. In an interactive terminal, `init` asks how to integrate; in CI/non-interactive use it preserves both files and reports that `/run` or `deltafuse next --json` is the explicit activation path. Choose deterministically with `--agents-md=bridge|preserve|replace`. `bridge` appends one small marked bridge to the effective file (`AGENTS.override.md` takes precedence); `replace` replaces that existing effective file and requires an interactive second confirmation. The full Worker contract stays in generated `run` and lifecycle skills.

- **link** when the framework checkout lives inside the product (git submodule or vendor path, recommended `vendor/deltafuse`): each adapter skill is a relative symlink to `process/skills/<name>`. Cursor sees live skills after `git submodule update`. `init --force` only refreshes `.deltafuse/lock.yaml`. Do not commit the adapter links. On Windows without symlink privilege the installer may create a directory junction instead (absolute, machine-local).
- **copy** otherwise, and when the OS refuses symlinks: stamped snapshots marked `DO NOT EDIT`, with version, source URI, and content hash.

The installer does not create `docs/process/`, `docs/init/`, or `docs/todo/` in the product repository.

## Pinning and upgrades

Anything the Core owns uses the token `deltafuse` (no hyphen): the CLI, the Python package, the product pin `.deltafuse/`, and the git slug (`gste/deltafuse`). Nest the framework checkout at `vendor/deltafuse` so clone path and `lock.yaml` `source` match. Do not put the submodule in `.deltafuse/` — that directory is the pin, not the checkout.

```bash
git submodule add https://github.com/gste/deltafuse.git vendor/deltafuse
```

`.deltafuse/config.yaml` specifies the requested framework version and repository settings, including `workflow.leash`. `.deltafuse/lock.yaml` pins the resolved version, schema version and framework content hash, and nothing else. A key no reader has is refused as unknown: 3.4 removed `paths`, `workflow.auto_accept_decisions`, `workflow.integrity_profile`, `workflow.call_width`, `workflow.schema_version` and `project.capability_catalog`, and `deltafuse init --force` takes them out of an existing config (its `init` record vouches for that). `workflow.tests` holds the human's test templates; the Core builds every test run from them (see Kernel evidence).

The framework content hash is a content identity: text files are hashed with CRLF read as LF, so a CRLF and an LF checkout of the same framework pin the same hash.

For framework releases, `VERSION` is the single machine-readable version source. Package metadata reads it dynamically, and installer templates contain a schema-valid `0.0.0` marker that each installer replaces from `VERSION`. A version bump therefore edits `VERSION` plus the human release entry in `CHANGELOG.md`; generated assets are synchronized without embedding the release number.

Re-running the installer with `-Force` (PowerShell) or `--force` (Bash) performs an explicit framework upgrade. It updates the requested version in config and lock. Linked adapters follow the nested checkout; copied adapters are regenerated. Product-owned specification, Changes, Decisions, host instruction files, and existing templates stay. Before updating lock:

1. Review active Changes and their recorded framework/schema versions.
2. Complete them on the current version, or have the human close each: `deltafuse decide <change-dir> --close --status rejected|superseded --note "<why>"` works from any status before `converged`, also when the Core no longer matches the lock.
3. Re-run the installer and validate product layout.

Never edit adapter skills (copied snapshots or the canonical files they link to) or create a local process fork. Product-specific routing and repository conventions belong in `.deltafuse/config.yaml` and, if the host chooses one, its own concise `AGENTS.md`.

## First operation

| Product state | Operation |
|---|---|
| No accepted specification baseline | Set `project.baseline: draft`, run `/intake`, then perform Bootstrap via Analyze and Specify |
| Accepted specification exists | Set `project.baseline: accepted`, create Changes via `/intake` |

The initial capability catalog is proposed by AI and accepted by a human. After acceptance, capability changes require explicit catalog deltas.

Fresh `init` sets `workflow.leash: advisory`: every gate ends with the leash's own requirements - `<gate>.phase` (what the step changed since it began, by the manifests) and `<gate>.scope` (the result of the diff against the write sets of the Changes in it, [leash.md](./contracts/leash.md)) - and `advisory` records what they find in the gate record (`act.leash`, and on stderr) without refusing, so the check does not depend on the Worker running `deltafuse leash`. A human's own commit outside every Change (a README line, `.gitignore`, a change of a setting) is allowed with `deltafuse decide <product-root> --allow <path> --note "<why>"`, committed with the record it writes; `--no-verify` is not needed, and CI passes it too. `workflow.base_branch` names the main branch the hook judges from when it is not `origin/HEAD`, `main` or `master`; a branch that adopts DeltaFuse while the main branch has none is judged from the commit that installed it there, and only that commit is not judged; `workflow.human_gates: [spec, plan]` adds the `plan` Human Gate, where the human accepts a Change's write set before Decompose closes. `off` turns it and the hook off. After `project.baseline: accepted`, set `workflow.leash: enforce` (then `done` refuses to record a gate while a path is outside the step's phase or every write set) and re-run the installer (`deltafuse init --force`). That writes a local git `pre-commit` hook that runs `deltafuse leash` even if the Worker never types the command, and the same script as `pre-merge-commit`, the hook a clean `git merge` runs instead (an older install has only the first: run `deltafuse init` again). The hook runs the interpreter that ran the installer (its absolute path is written into the hook, which is not part of the repository); `DELTAFUSE_PYTHON` overrides it, and `python` on PATH runs only when that interpreter is gone - running `init` again on another machine rewrites it. A GitHub Action template (`.github/workflows/deltafuse-leash.yml`) is copied once and is optional. per-ankh and fuse-map turn `enforce` on themselves. `advisory` still runs the hook; the commit is not blocked. `off` means no hook; invoking `deltafuse leash` still fails on violations. A config without `workflow.leash` is read as `enforce` everywhere. The product root must be the root of its git repository (or have no git): in a subdirectory of a repository `init` and `leash` refuse. Hooks are not cloned: on a fresh clone `deltafuse leash` and `validate-layout` warn that no hook runs the leash, and `deltafuse init <product-root>` installs it. `init.ps1` resolves a relative target against PowerShell's current location; pass an absolute path when in doubt.

## Kernel evidence

The Worker writes tests and production files. The Core runs the tests and records proof; the Worker writes no test command (3.4). The human declares the templates in `.deltafuse/config.yaml` - a human setting, read as committed:

```yaml
workflow:
  tests:
    kind: maven            # maven | gradle | pytest: which report the Core reads, how {tests} expands
    suite: mvn -B test
    select: mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}
    report: [target/surefire-reports]   # optional; by default where the kind leaves its XML
    timeout: 900           # optional, seconds
    check: python {script} # docs/ops routes: the check file the Worker writes
```

`init` writes them for a new product by its build (`pom.xml`, a Gradle build, else pytest). `{tests}` is filled by the Core: Maven `Class#a+b,Other`, Gradle `--tests X` pairs, pytest node ids; a nested class is selected by its top-level class, more than 50 tests by class or file. The Core adds only report options: pytest `--junitxml=<file>`, `--tb=long`, `-p no:cacheprovider` (and clears `PYTEST_ADDOPTS`, `PYTEST_PLUGINS`); Maven `-DtrimStackTrace=false`.

```text
deltafuse evidence <change-dir> --phase red --task TASK-001     # the task's tests written since Decompose
deltafuse evidence <change-dir> --phase green --task TASK-001   # the tests that Red froze, on their own
deltafuse evidence <change-dir> --phase suite                   # the whole suite on the current tree, on request
```

The Core reads the runner's JUnit XML test by test. Red is an assertion that failed, or an exception whose top frame of the project is in product code (a stub that throws). An exception in the test's own code or a helper of it, one with no frame of the project, a test that could not run or is absent refuse Red, naming the type, the message and `path:line`. Green passes when every frozen test passed in that run and a non-test file of the task's `allowed_paths` changed since Red. The whole suite runs once per tree of the code (`evidence/suite/<16 hex of tree.code>.yaml`): `done` runs it as the baseline at `decomposed` (a red baseline halts for the human) and before `implemented`; the frozen Red tests of tasks without a Green are expected failures there - another live Change's too, which share the tree (its gates judge them, not this Change's). Timeouts: `workflow.tests.timeout`, else 1 800 s for the baseline and `max(120, 3 x its duration)` after it. A command after `--` is refused (exit 2) and nothing runs. The Core stamps the YAML; the `declared` gate (`declared.red`) rejects a schema-valid file that was not written by `deltafuse evidence`.

## Kernel coverage

After routing and one slice per primary capability, the Core writes the claim matrix itself when `done` records the `analyzed` gate (again at `implemented` and `converged`, with the evidence summary). Workers do not hand-write `coverage.yaml`; there is no coverage command.

## Specify one slice

After Analyze, `deltafuse next` names one slice to specify (`specified.slice`). Write only that slice's `spec_refs`. Do not load the whole `docs/spec/**` tree. When the slice is written, `deltafuse done` records its Specify; when every slice has its record and the delta passes the machine checks, `next` halts for the human's verdict. The `specified` gate is the human's: their acceptance records it.

## Next work

Do not pass a Change id unless you mean a specific package. The Core names one requirement - the first that does not hold, a Worker's before a human's - and the Worker ends its work with `done`:

```text
deltafuse next
deltafuse next --json
deltafuse next <change-dir> --explain
deltafuse done <change-dir>
deltafuse issue <change-dir> [--task TASK-001] --note "<what is wrong>"   # the Worker's problem, for the human
deltafuse decide <change-dir> --decision DEC-0001 --status accepted --note "<the answer>"
deltafuse decide <change-dir> --spec --status accepted
deltafuse return <change-dir> --to specify --note "<why>"                  # the human sends the Change back
deltafuse decide <change-dir> --dismiss <seq> --note "<why>"               # the human dismisses the Worker's issue
deltafuse decide <change-dir> --close --status rejected --note "<why>"
```

`next --json` (schema 2) names the Change, gate, step, skill, `requirement` (`id`, `owner`, `unit`), `instruction`, `errors`, `read`/`write` and `do` - the commands, the last of them `deltafuse done <change-dir>` - and, for a requirement the Core runs tests for, `run` (`template`, `command`, `tests`, `timeout`): what `deltafuse evidence` or the next `done` will start (a `core` requirement, the whole suite, is run by `done` itself). It exits 0 for a Worker's requirement or nothing left, 1 for a halt for the human, 2 when the product cannot be read. `--human` prints the same answer as text for a human Worker; `--explain` lists every gate of a Change with the answer of each requirement, read only. `done` records the step's bit when its requirement is the first unmet one, then every gate whose requirements all hold; it answers like `next`, plus `recorded`, and exits 0 when it recorded something or the Worker's work is still ahead, 1 when it stopped at errors or at the human, 2 when it cannot move the Change. `deltafuse decide` is the only writer of the human's verdicts; editing frontmatter closes nothing. `--spec --status accepted` is taken only when the specification is the first thing left (every slice specified, the delta through the machine checks); `--status rejected` is never blocked - it voids `specified` on, so every slice is specified again. Accepting covers the text of the cited requirements: if it is edited afterwards the gates refuse until it is restored or accepted again. `--close --status rejected|duplicate|superseded|not-reproduced --note "<why>"` closes a Change without converging it and moves it to the archive (docs/state-machine.md).

**Human Gate password (optional).** `deltafuse gate-password set` stores a salted PBKDF2 hash in `.deltafuse/gate-password.yaml` (Core-owned: the leash refuses it in a Worker diff). From then on `decide` asks for the password in the terminal before it writes anything, and refuses when stdin is not a terminal; there is no flag or environment variable for it. Each receipt records `human_check: password` or `none`. `next --json` says which applies: `halt.human_check` is `none` (buttons in the chat) or `password` (`halt.terminal_required`: the prompt lists the commands for the human to run in a terminal), and a `decide` refused for lack of a terminal prints the command to type. `gate-password clear` and a change need the current password; `gate-password status` shows whether it is on. The password guards the `decide` command, not the journal: against a model that forges files by hand, isolate the Worker on the host.

Default LLM entry is `/run` (through-mode): `deltafuse next`, load that skill, do the instruction, `deltafuse done`, continue in the same session. Do not wait for pasted `/analyze` … `/verify`. When `next --json` has a `halt` of kind `decision`, `spec` or `blocked`, present `halt.choices` as host buttons from the [halt contract](./contracts/halt.md), wait, then run only `choice.command`. `inspect` (`command: null`) means stop. Single-step skills restart one step after a problem.

Generated skills bind the Worker to an LLM for one step: they hold the step's judgement and write Change files. The protocol - `next`, the instruction, `done` - is written once, in `/run`. They do not pick the next slash command.

A halt for the human exits 1 with `halt.choices`; nothing left exits 0 with a `done` halt when there is no new intake.

## Worker bench

Install a product sandbox, let any Worker fill it, then score **from a judge host** that has the pack. The Core does not call a model. The Worker must not run `deltafuse-bench score`. Attempts come from the Core journal, not from the Worker.

```text
deltafuse-bench init M02-policy-stats <product-dir>
deltafuse-bench score <product-dir> --pack <deltafuse-bench-checkout-or-case-dir> --json --label cursor+opus-5 --out-file ../scores/opus.json
deltafuse-bench compare ../scores/opus.json ../scores/flash.json
```

See [bench.md](./bench.md). The pack is the deltafuse-bench checkout or a case directory; oracle and hidden tests stay in the deltafuse-bench pack.

## Host halt

`deltafuse next --json` `halt` is the host button contract ([halt.md](./contracts/halt.md)). Render every `choices[].label`. Run only `choice.command` from the product root. `inspect` (`command: null`) means stop. Do not add merge or `git push` buttons. Core does not draw UI.

## Write envelope

`deltafuse next --json` `write` is the allow-list of paths the Worker may write ([leash.md](./contracts/leash.md)). The host MUST restrict write-tools to it. If it cannot, `/run` still calls `deltafuse leash` before leaving the step (not a substitute for the git hook). `deltafuse leash` compares the git diff (or `--file`) to ready envelopes. Intake must not write `src/**`. The leash judges every path that is not exempt, not only `src/**` and `tests/**`: no open step plus any dirty product file (`pom.xml`, `README.md`, `.gitignore`, the CI workflow included) is an orphan and fails. To let a Change write a file outside the code roots, the human names it in `workflow.code_roots` (`[src/**, tests/**, pom.xml]`) and the task in `allowed_paths`. When `next` halts for the human, `write` is empty and product-code write tools stay off. `docs/spec/**` is an orphan only after `project.baseline: accepted`. `docs/intake/**`, `docs/archive/**`, `.deltafuse/**` and `AGENTS.md` are not orphans. `workflow.leash: advisory` reports the same violations and exits 0. `enforce` installs a git hook and (optional) CI job; `off` does not. Reading the diff needs a git repository with at least one commit: a freshly inited product with no commit gets exit 2 and a message saying to make the initial commit (`--file` skips the diff); the pre-commit hook lets that first commit through. `--file` takes a path as typed (absolute, with `..`) and refuses one outside the product. Fuse-map UI and Cursor buttons live outside `src/deltafuse/**`.

```text
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py
```

## Artifact Writer

Core provides a schema-driven serialization and validation service for Change package artifacts ([artifact-writer.md](./contracts/artifact-writer.md)).

### The Worker's path: `artifact write`

The Worker writes structure only through the Writer; it writes prose (the body) and
the fields the kind's form names, and the Core writes `id`, `change`, a slice's
`claims`, the file and one `write` record (3.4 П10):

```text
deltafuse artifact write --kind task --change docs/changes/CHG-101 --input task.json
```

`task.json` is `{"identity": "TASK-001", "fields": {...}, "body": "prose"}`; `next --json`
hands it out as the requirement's `form` with what the Core knows filled in and the valid
values listed. No file yet: it is created; a file: the fields given replace theirs. The
same write twice is a no-op; a refusal (exit 1) is the same form with the errors by field.
A `spec-delta` write names its slice and replaces that slice's section of prose. A host
with tool calling exposes the same input as a typed tool.
Kinds: `change`, `request`, `routing`, `slice`, `spec-delta`, `task`, `decision` (a proposed Decision under
`docs/decisions/`) - each defined once in `src/deltafuse/core/model.py`, with the step it is written until
(docs/contracts/artifact-writer.md). A file of a kind whose bytes are not the ones its last record names was
written by hand: the leash refuses it, and the gates (`open.package`) name it.

`artifact write` is the Writer's only command: the earlier `describe`, `create`, `update`,
`validate` and `update-index` subcommands were removed in 3.3.9 - no skill used them. Since 3.4
`change.yaml` holds no index of the Change's files.

### Legacy Artifacts
Existing artifacts are never automatically rewritten or bulk-migrated; the Writer reads manually authored ones. New writes of `routing.yaml`, `spec-delta.md`, slices and tasks go through the Writer: the leash judges only what changed since its base, so artifacts already committed are not affected.

### Transaction Recovery Procedure
A Writer operation (`artifact write`) is one file and one `write` record in the Change's `receipts.jsonl` (3.4 П10). A write cut between the two is finished by running the same write again: the bytes are already there, so only the record is appended. A file whose bytes no record vouches for was edited by hand; the Writer then takes only a whole write of the kind.



## External boards

A read-only UI (fuse-map) must consume the [board snapshot contract](./contracts/board-snapshot.md) for both cards and board layout (columns + steps). It must not parse `docs/changes/**` or hardcode the lifecycle. The installer does not copy `docs/contracts/**` into the product. Fuse-map pins `schema_version` in its own repository. This framework does not ship a board UI.

```text
deltafuse board <product-root> --json
deltafuse board <product-root> --json --archive
```

Stdout is one JSON object. No product files are written. Missing `.deltafuse/lock.yaml` is a hard error, not an empty board.


## Recovery

- A gate's record is the act's only write, so nothing is left half-done; an interrupted close (the record written, the rename not) is finished by `deltafuse done <change-dir>`.
- No Change, task or slice stores a status: a `status` written by hand is a schema error, and it moves nothing. Hand edits are never migrated.
- Artifacts from unsupported schema versions stop with a `schema_version` diagnostic and are left untouched; migrate them manually to v3.
- Artifact versioning (V3-FIX-013): `change` and the capability catalog carry an explicit `schema_version: 3`, `evidence` `schema_version: 4` (3.4: the Core's runs; schema 4 only). Change-nested artifacts (`tasks/**`, `slices/**`, `decisions/**`, `spec-delta` frontmatter, `routing.yaml`, `coverage.yaml`) inherit the schema version of their parent Change artifact — they carry no version of their own and are validated fail-closed through the Change contract.
- Verify the whole product contract any time with `deltafuse validate-config .`.
- The Core's records of a Change live in the Change: `docs/changes/<dir>/receipts.jsonl` (every gate, step `done`, Writer write, `decide` and the archive, chained by `seq`/`prev`/`digest`), `manifests/` (the code, specification and Change manifests the records name) and `snapshots/` (the declaring gate's copies); they go to the archive with it, so two branches with a Change each merge without a conflict. A verdict on a Decision without a Change, the human's allowance and `init` are files of their own in `.deltafuse/receipts/` (commit them; `git add -f` where `.deltafuse/` is excluded). A record lost or edited by a bad merge or by hand stops the Change with the record's `seq`; restore the journal from version control. The `broker-signed` profile was removed (its key lived in the repository); use the Human Gate password.
- Upgrading a 3.3 product is one hard switch: `deltafuse init <product-root> --force` (no active Change, no open Writer transaction) moves `.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`, the Writer's `receipts/tx-*.json` and `snapshots/` byte for byte to `docs/archive/legacy-3.3/`, and writes an `init` record of what it wrote and moved, with what it found there (`was`); the upgrade commit passes the hook by that record, without `--no-verify`. An edit of the human's settings lying on the disk before the upgrade is not the record's: allow it (`deltafuse decide <product-root> --allow .deltafuse/config.yaml`), before or after `init --force`. Until then the 3.4 Core refuses the product with that command. Archived 3.3 Changes stay as they are: history without a journal of their own.
