# Integrating DeltaFuse

[**English**](using.md) | [Русский](using.ru.md)

DeltaFuse is installed as a versioned external framework. The product repository stores product state and a thin integration layer, but never a copy of canonical process documentation.

## Install

> **DF3-005**: two supported channels — nested source checkout (`vendor/deltafuse`) or a wheel. The wheel ships the immutable runtime asset bundle (schemas, templates, skills) and needs no source checkout. Scaffold new Changes with `deltafuse new <change-id> --route code|docs|ops` — it never closes Intake. Upgrades fail closed while active Changes exist; evidence stamps are never re-signed.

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

`.deltafuse/config.yaml` specifies the requested framework version and repository settings, including `workflow.leash` and `workflow.auto_accept_decisions`. `.deltafuse/lock.yaml` pins the resolved version, schema version, framework content hash, and `auto_accept_decisions`. Re-run the installer after changing `auto_accept_decisions` so lock matches config. `workflow.evidence_timeout` is how many seconds `deltafuse evidence` lets the test command run (default 90; a Maven or Gradle build that compiles the module first needs more); `--timeout` overrides it for one call. (`workflow.call_width` was retired in 3.3.6; an older config or lock that carries it is accepted and ignored.)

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

Fresh `init` sets `workflow.leash: advisory`: `deltafuse advance` runs the leash itself before it writes each receipt and reports a write outside the step's envelope (in the journal and on stderr) without refusing, so the check does not depend on the Worker running `deltafuse leash`. `off` turns it and the hook off. After `project.baseline: accepted`, set `workflow.leash: enforce` (then `advance` refuses while a path is outside the envelope) and re-run the installer (`deltafuse init --force`). That writes a local git `pre-commit` hook that runs `deltafuse leash` even if the Worker never types the command. The hook runs the interpreter that ran the installer (its absolute path is written into the hook, which is not part of the repository); `DELTAFUSE_PYTHON` overrides it, and `python` on PATH runs only when that interpreter is gone - running `init` again on another machine rewrites it. A GitHub Action template (`.github/workflows/deltafuse-leash.yml`) is copied once and is optional. per-ankh and fuse-map turn `enforce` on themselves. `advisory` still runs the hook; the commit is not blocked. `off` means no hook; invoking `deltafuse leash` still fails on violations. A config without `workflow.leash` is read as `enforce` everywhere. The product root must be the root of its git repository (or have no git): in a subdirectory of a repository `init` and `leash` refuse. Hooks are not cloned: on a fresh clone `deltafuse leash` and `validate-layout` warn that no hook runs the leash, and `deltafuse init <product-root>` installs it. `init.ps1` resolves a relative target against PowerShell's current location; pass an absolute path when in doubt.

## Kernel evidence

The Worker writes tests and production files. The Core records proof:

```text
deltafuse evidence <change-dir> --phase red --task TASK-001 --changed-path tests/test_foo.py -- pytest tests/test_foo.py -q
```

Import/syntax failures and `_`-prefixed Red tests are not authentic. The Core stamps the YAML; the `declaring` gate (`advance`, or the read-only `check-gate`) rejects a schema-valid file that was not written by `deltafuse evidence`.

## Kernel coverage

After routing and one slice per primary capability, the Core writes the claim matrix. Workers do not hand-write `coverage.yaml`:

```text
deltafuse coverage <change-dir>
```

Then `deltafuse advance <change-dir> --gate analyzed`. Re-running keeps existing `tasks` / `evidence` / `status`.

## Specify one slice

After Analyze, `deltafuse next --step specify` names one unspecified slice. Write only that slice's `spec_refs`. Do not load the whole `docs/spec/**` tree. When every slice is `specified`, `specify_pass` is `close`: propose the specification with `deltafuse state <change-dir> --change --status specification-proposed`, then run `deltafuse next`. Do not propose mid-set. The `specified` gate is the human's: their verdict applies it, so the Worker never runs `advance` in Specify.

## Next work

Do not pass a Change id unless you mean a specific package. The Core picks the first ready item:

```text
deltafuse next
deltafuse next --list
deltafuse next --human
deltafuse next --step declare --json
deltafuse decide <change-dir> --decision DEC-0001 --status accepted
deltafuse decide <change-dir> --spec --status accepted
deltafuse decide <change-dir> --close --status rejected --note "<why>"
```

`--human` is the same step for a human Worker: read/write globs, `evidence` where needed, then `deltafuse advance --gate <gate>`. Not a second process. `deltafuse decide` is the only writer of DEC/spec `accepted` or `rejected`; editing frontmatter does not close the Human Gate. `--spec --status accepted` requires the Change to be at `specification-proposed`: proposing is what runs the machine checks on the spec delta, so `decide` refuses an acceptance the Worker never proposed and writes nothing - it names the errors the proposal would be refused for. `--status rejected` is never blocked; a human can always say no - and on a specification already accepted it returns the Change to `analyzed`, to be proposed again or closed. Accepting covers the text of the cited requirements: if it is edited afterwards the gates refuse until it is restored or accepted again. `--close --status rejected|duplicate|superseded|not-reproduced --note "<why>"` closes a Change without converging it; it is the only writer of those statuses (docs/state-machine.md).

**Human Gate password (optional).** `deltafuse gate-password set` stores a salted PBKDF2 hash in `.deltafuse/gate-password.yaml` (Core-owned: the leash refuses it in a Worker diff). From then on `decide` asks for the password in the terminal before it writes anything, and refuses when stdin is not a terminal; there is no flag or environment variable for it. Each receipt records `human_check: password` or `none`. `next --json` says which applies: `halt.human_check` is `none` (buttons in the chat) or `password` (`halt.terminal_required`: the prompt lists the commands for the human to run in a terminal), and a `decide` refused for lack of a terminal prints the command to type. `gate-password clear` and a change need the current password; `gate-password status` shows whether it is on. The password guards the `decide` command, not the journal: against a model that forges files by hand, isolate the Worker on the host.

Default LLM entry is `/run` (through-mode): `deltafuse next`, load that skill, continue in the same session. Do not wait for pasted `/analyze` … `/verify`. When `next --json` has `halt.kind` `decision` or `spec`, present `halt.choices` as host buttons from the [halt contract](./contracts/halt.md), wait, then run only `choice.command`. `inspect` (`command: null`) means stop. Single-step skills restart one step after a problem.

Generated skills bind the Worker to an LLM. They write Change files, close the gate with `deltafuse advance <change-dir> --gate <gate>` (the Core checks and stamps in one call; `check-gate` is a read-only preview), then run `deltafuse next` in this same session. They do not pick the next slash command.

Empty ready queue exits non-zero and prints blocked items (DEC, spec gate) plus `halt.choices`, or a `done` halt when there is no new intake.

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

`deltafuse next --json` `envelope` is the allow-list of paths the Worker may write ([leash.md](./contracts/leash.md)). The host MUST restrict write-tools to `envelope.write`. If it cannot, `/run` still calls `deltafuse leash` before leaving the step (not a substitute for the git hook). `deltafuse leash` compares the git diff (or `--file`) to ready envelopes. Intake must not write `src/**`. The leash judges every path that is not exempt, not only `src/**` and `tests/**`: a null envelope plus any dirty product file (`pom.xml`, `README.md`, `.gitignore`, the CI workflow included) is an orphan and fails. To let a Change write a file outside the code roots, the human names it in `workflow.code_roots` (`[src/**, tests/**, pom.xml]`) and the task in `allowed_paths`. When `halt.kind` is `decision` or `spec`, `envelope` is null and product-code write tools stay off. `docs/spec/**` is an orphan only after `project.baseline: accepted`. `docs/intake/**`, `docs/archive/**`, `.deltafuse/**` and `AGENTS.md` are not orphans. `workflow.leash: advisory` reports the same violations and exits 0. `enforce` installs a git hook and (optional) CI job; `off` does not. Reading the diff needs a git repository with at least one commit: a freshly inited product with no commit gets exit 2 and a message saying to make the initial commit (`--file` skips the diff); the pre-commit hook lets that first commit through. `--file` takes a path as typed (absolute, with `..`) and refuses one outside the product. Fuse-map UI and Cursor buttons live outside `src/deltafuse/**`.

```text
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py
```

## Artifact Writer

Core provides a schema-driven serialization and validation service for Change package artifacts ([artifact-writer.md](./contracts/artifact-writer.md)).

### The Worker's path: `artifact write`

The Worker writes structure only through the Writer; it writes prose (the body) and
names fields, and the Core writes `id`, `change`, `status`, a task's
`context_budget`, the file and the `change.yaml` index (roadmap item 1):

```text
deltafuse artifact write --kind task --change docs/changes/CHG-101 --input task.json
```

`task.json` is `{"identity": "TASK-001", "fields": {...}, "body": "prose"}`. No file
yet: it is created; a file: only the fields given change, and the Core reads the
expected sha256 itself. `spec-delta` lists merge per slice and its prose is
appended. A host with tool calling exposes the same input as a typed tool.
Kinds: `task`, `slice`, `routing`, `spec-delta`, `change`, `decision` (a proposed Decision under `docs/decisions/`). The leash refuses a
`routing.yaml`, `spec-delta.md`, slice or task file whose bytes neither the Writer
nor the Core (`deltafuse state`, `decide`) produced.

`artifact write` is the Writer's only command: the earlier `describe`, `create`, `update`,
`validate` and `update-index` subcommands were removed in 3.3.9 - no skill used them, and
`write` creates or updates and keeps the `change.yaml` index itself.

### Legacy Artifacts
Existing artifacts are never automatically rewritten or bulk-migrated; the Writer reads manually authored ones. New writes of `routing.yaml`, `spec-delta.md`, slices and tasks go through the Writer: the leash judges only what changed since its base, so artifacts already committed are not affected.

### Canonicalization Opt-in
Noncanonical metadata of an existing artifact is not reformatted without explicit consent: the service API (`ArtifactService.update`) takes a `canonicalize_metadata` opt-in together with the expected target hash. The CLI exposes no such option.

### Transaction Recovery Procedure
Every Writer operation (`artifact write`) first finishes what an interrupted one left in `.deltafuse/journal/`, under `ProductMutationLock`, judged by the target's bytes: a target that already holds the expected result gets its `write` record in the Change's journal and the transaction is `committed`; one that still holds the previous bytes has its transaction `cancelled` (the file was never replaced); anything else - say, the file was edited by hand after the crash - is marked `ambiguous_stopped` and left for the human. A corrupt journal record stops the write.



## External boards

A read-only UI (fuse-map) must consume the [board snapshot contract](./contracts/board-snapshot.md) for both cards and board layout (columns + steps). It must not parse `docs/changes/**` or hardcode the lifecycle. The installer does not copy `docs/contracts/**` into the product. Fuse-map pins `schema_version` in its own repository. This framework does not ship a board UI.

```text
deltafuse board <product-root> --json
deltafuse board <product-root> --json --archive
```

Stdout is one JSON object. No product files are written. Missing `.deltafuse/lock.yaml` is a hard error, not an empty board.


## Recovery

- A Change stuck mid-transition: run `deltafuse advance <change> --gate <gate>` again — the last receipt is authoritative and the pending status write is completed.
- A status that disagrees with the last receipt halts the queue: close or migrate the Change, or hand the artifact back to Core via `advance`. Hand edits are never migrated.
- Artifacts from unsupported schema versions stop with a `schema_version` diagnostic and are left untouched; migrate them manually to v3.
- Artifact versioning (V3-FIX-013): `change`, `evidence`, and the capability catalog carry an explicit `schema_version: 3`. Change-nested artifacts (`tasks/**`, `slices/**`, `decisions/**`, `spec-delta` frontmatter, `routing.yaml`, `coverage.yaml`) inherit the schema version of their parent Change artifact — they carry no version of their own and are validated fail-closed through the Change contract.
- Verify the whole product contract any time with `deltafuse validate-config .`.
- The Core's records of a Change live in the Change: `docs/changes/<dir>/receipts.jsonl` (every `advance`, `state`, Writer write, `decide` and `archive`, chained by `seq`/`prev`/`digest`), `manifests/` (the code, specification and Change manifests the records name) and `snapshots/` (the declaring gate's copies); they go to the archive with it, so two branches with a Change each merge without a conflict. A verdict on a Decision without a Change, the human's allowance and `init` are files of their own in `.deltafuse/receipts/` (commit them; `git add -f` where `.deltafuse/` is excluded). A record lost or edited by a bad merge or by hand stops the Change with the record's `seq`; restore the journal from version control. The `broker-signed` profile was removed (its key lived in the repository); use the Human Gate password.
- Upgrading a 3.3 product is one hard switch: `deltafuse init <product-root> --force` (no active Change, no open Writer transaction) moves `.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`, the Writer's `receipts/tx-*.json` and `snapshots/` byte for byte to `docs/archive/legacy-3.3/`, and writes an `init` record of what it wrote and moved; the upgrade commit passes the hook by that record, without `--no-verify`. Until then the 3.4 Core refuses the product with that command. Archived 3.3 Changes stay as they are: history without a journal of their own.
