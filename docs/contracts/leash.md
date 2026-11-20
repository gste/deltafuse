# Write envelope (DeltaFuse ↔ leash / host)

[**English**](leash.md) | [Русский](leash.ru.md)

Machine schema: [leash.schema.yaml](leash.schema.yaml) (contract v1).

This is the **producer-canonical** write envelope. `deltafuse leash`, a git hook, or a host pins the same schema. It is not a product artifact schema; the installer must not copy `docs/contracts/**` into a product.

Producer: `deltafuse next --json` (`deltafuse.core.protocol.next_payload`). Since 3.4 (`schema_version: 2`) the envelope is not a nested `envelope` object: it is the answer's `step`, `change`, `read` and `write` (the task is `requirement.unit`), and this schema validates those fields. Guard: `deltafuse leash`. Core does not draw UI and does not `git push`.

The envelope is either those fields with a non-empty `write`, validating against this schema, or absent: `write` is empty when there is no ready Worker step (Human Gate, blocked, or `halt.kind: done`). Every path in the diff that is not exempt and that no envelope covers is an **orphan**: `deltafuse leash` MUST fail (unless `advisory`), with no envelope as with an open one. `docs/spec/**` is an orphan only after `project.baseline: accepted`. The exempt paths are listed under "What is exempt" below; there are no others.

## Roles

| Party | Where | Duty |
|---|---|---|
| Producer | DeltaFuse Core | Emit `step`, `change`, `read`, `write` that validate when a Worker step is selected. Own `write[]`. |
| Guard | `deltafuse leash` | Compare git diff (or `--file`) to the step's `write`. No product writes. |
| Host | Cursor, IDE, fuse-map | MUST restrict write tools to the `write` of `next --json`. MUST NOT invent extra globs. Fuse-map UI and Cursor buttons live outside `src/deltafuse/**`. |
| Worker | LLM or human | Write only inside `write[]`. Does not choose the envelope. |

## Transport

```text
deltafuse next <product-root> --json
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py --file docs/changes/CHG-001/request.md
```

| Rule | MUST |
|---|---|
| Ready Worker step | `halt` is JSON `null`, the envelope fields validate, `write` is non-empty. |
| Human Gate / nothing to run | `write` is empty. Every non-exempt path in the diff is an orphan and fails. |
| Orphan edit | Every path MUST be covered by an envelope of its Change, not only `src/**`, `tests/**` and ops/deploy: `pom.xml`, `conftest.py`, `README.md`, `CHANGELOG.md`, `.gitignore`, the CI workflow are the product's files. `docs/spec/**` MUST after `project.baseline: accepted`. Docs/ops route MUST NOT cover `src/**`. A Change writes a file outside the default roots only when the human names it in `workflow.code_roots` (a glob or a file such as `pom.xml`) and the task names it in `allowed_paths`; otherwise the human commits it (`git commit --no-verify`), and CI still judges the range. |
| What is exempt | `.deltafuse/**` (the product-level records, the lock, the config and the 3.3 journal names keep their own guards below), `docs/intake/**`, `AGENTS.md`, `docs/archive/**` (the Core's archive of closed Changes and the intake sources Intake moves there), `docs/spec/**` while `project.baseline` is `draft`, and interpreter caches where a cache lies (below). Nothing else: `README.md` by name and `CHANGELOG.md` are judged. |
| Paths | One normal form: relative to the product root, `/`, no `.`/`..`/empty segment, no drive. `--file` resolves what was typed (an absolute path inside the product, `..`) and refuses a path that leaves the product. A task's `allowed_paths` and `forbidden_paths` MUST already be in that form: the decomposed gate and the Writer refuse anything else. |
| Change scope | An envelope names its own Change directory (`docs/changes/<dir>/...`), never `docs/changes/*/`. In those globs `*` is one path segment and `**` any depth. A Change that had converged at the base and was not reopened since opens no envelope; a file of a Change that no envelope covers fails whether or not another step is ready. |
| Tasks | A task opens a Declare/Implement envelope only as Decompose left it: its file must be in the commit that recorded the Change's latest `decomposed` record (in the Change's own `receipts.jsonl`, live or archived), and its `allowed_paths` are never wider than in that commit. While that record is uncommitted the leash cannot date the task; the Writer refuses a new task, and new `allowed_paths`/`forbidden_paths` for any task, once the Change's records say Decompose is closed. |
| Archived Change | Closing a Change (`done` after `converged`, `decide --close`) moves it to `docs/archive/changes/`. An archived Change is closed: a write to a file of a Change that was archived at the base fails (FW-11). A Change archived in the judged diff counts like an active one: its receipts and its archived tasks give the same envelopes. A Change file missing from the judged tree is a move, not a deletion, when that Change is archived there and the archive holds the file. |
| Repository layout | The product root MUST be the root of its git repository (or have no git). In a subdirectory of a repository `deltafuse init` and `deltafuse leash` refuse, and `done` reports `leash not checked` with the reason. A monorepo layout is a roadmap item. |
| Pinned Core | The hook and `deltafuse leash` (every mode) refuse, exit `2`, when the running Core is not the one `.deltafuse/lock.yaml` pins or the config asks for another framework than the lock holds: a diff is not judged by another Core's rules. |
| Rewinds | A `decide` record with `void_from` is a step boundary like a gate: a reopened gap (back to Analyze, `intake` stands), a rejected specification (back to Specify, `analyzed` stands), a reopened task (back to Declare, `decomposed` stands). The chain goes on from the step after the gate that stands, and `done` judges the step from the commit before the one that recorded it. |
| First commit | The hook lets a commit with no parent through, and a commit or range whose base has no `.deltafuse/lock.yaml` (the one that installs DeltaFuse): there is nothing to judge it against. Every later commit is judged. |
| Missing hook | Hooks are not cloned, and `core.hooksPath` set after `init` moves git away from the installed hook. `deltafuse leash` (`warnings` in the JSON, and stderr in both modes), `deltafuse next` (`warnings` in the `--json` snapshot, stderr with `--human`) and `validate-layout` (stderr, not an error) say when the leash is on and no hook runs it; `deltafuse init` installs it. Not in CI (`CI` set). When a diff is not judged at all (the first commit, a base without DeltaFuse), the payload carries `note` and the text mode prints it as `leash: not judged: <note>`. |
| Code roots | `src/**` and `tests/**` above stand for the product's code roots: `workflow.code_roots` in `.deltafuse/config.yaml` when set (for example `[svc/src/**]`), else those two. The hook and `deltafuse leash` judge orphan product edits and the Declare/Implement envelopes against the same roots `deltafuse next` puts in `read` and `write`. |
| Intake `write` | MUST NOT include `src/**`. |
| Declare/Implement | Declare keeps `tests/**` and Red evidence globs, not `src/**`. Implement keeps `tests/**` and shrinks product paths to task `allowed_paths`. Under `workflow.code_roots` the test side is every root whose own directories are a test directory (`svc/tests/**`, `app/src/test/**`); a root that holds code and tests alike (`src/**` of a Maven module) opens only the task's `allowed_paths`, the test included. A code root may be one file (`pom.xml`). |
| `leash` side effects | Zero product writes. Diagnostics on stderr unless `--json`. |
| `workflow.leash` | Fresh `init` writes `advisory`. `off`: no hook, and `done` does not check. `advisory`: same violations, exit `0` (hook does not block commit); `deltafuse done` runs the same check before it records a gate and reports the violations without refusing. `enforce`: `done` does not record a gate while a path is outside the envelope. A product with no git or no commit cannot be judged: `done` says `leash not checked` with the reason and does not block. A missing key, or a value that is no mode, is `enforce` for every reader (the leash, the hook's guard, `done`, the installers). `enforce`: exit `≠ 0` when a path is outside `write`. `enforce` and `advisory` install a local `pre-commit` that runs `deltafuse leash`, in git's own hook directory (`core.hooksPath` when it points inside the repository or its git directory; a shared hooks directory outside it gets a message on how to call `.deltafuse/hooks/pre-commit` instead). The hook MUST NOT `git push`. |
| Mode and roots of a verdict | A diff is judged with the mode and code roots of the base's `.deltafuse/config.yaml`; a stricter mode in the judged or working tree applies at once. A commit that relaxes `workflow.leash` or changes `workflow.code_roots`, `workflow.test_commands`, `workflow.evidence_timeout` or `context.*` is itself outside every envelope: these are the human's settings, committed on their own. Evidence and the gates read the last four as committed (HEAD), not as an uncommitted edit leaves them. Within a step `done` keeps the mode the step started with. |
| Halt + envelope | When `halt` is an object (`decision`, `spec`, `blocked`), `write` is empty. Product-code write tools MUST stay off while those buttons are showing. |
| Diff since base | The guard judges the diff since `--base` (default `HEAD`) against the ready envelopes **and** the envelopes of every step each Change worked through since that base, read from the Change's own journal at the base and now (for a Change the diff archives, the journal at its old place). A finished step's writes are not judged against the step after it; a halt stops new work, not the record of work done. Declare/Implement add only the tasks whose file changed since the base, and only for a record `deltafuse evidence` stamped for that Change, task and phase; a declared task's `allowed_paths` are read from the task as declared at the base. |
| What is judged | The `pre-commit` hook judges the staged tree (the index against `HEAD`, bytes read from the index). `deltafuse leash` judges the working tree. `done` judges the whole step: every non-merge first-parent commit since the commit the step started from (the parent of the commit that recorded the Change's last `gate` record or voiding verdict in its `receipts.jsonl`) and the uncommitted diff, so a `git commit --no-verify` does not hide a write. `--base B --head H` (CI) judges `B...H`, from the merge base. Paths are read raw (non-ASCII names) and without rename detection (a move shows its deletion). |
| Core records (DF3-007) | The Core's records are judged before any envelope (3.4): a Change's `receipts.jsonl` (live or archived) passes only when the journal at the base is a prefix of it (records unchanged, also across the move to the archive) and its chain is intact - `seq` from 1 without a gap, each `prev` the digest of the record before, each `digest` its own, every record of that Change; an error names the Change's journal and the `seq`. A file in a Change's `manifests/` passes only when it rebuilds, along its `base` chain, to the manifest its name says; one in `snapshots/` only when its name is the digest of its content. A product-level record (`.deltafuse/receipts/<ts>-<digest12>.json`) is only ever added: a new one must be intact and named by its digest; a changed or removed one fails. Removing a Change's records passes only as the move to the archive. The 3.3 journal names (`.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`) are the Core's: nothing writes or reads them, and only the removal `init --force` records (it moves them to `docs/archive/legacy-3.3/`) passes. `.deltafuse/gate-password.yaml` (the Human Gate password hash) never belongs in a Worker diff. `.deltafuse/bench.yaml` is guarded the same way: it holds the `seed_hashes` a bench run scores `code.untouched` from, so it is written by the harness that initialized the product and by nobody else - a Worker that rewrote those digests would erase its own premature `src/**` edits. |
| Core writes | A path whose bytes - or whose removal - a record of the Core vouches for passes before any envelope: the union of the `paths` of every Change journal (live and archived) and of the product-level records, at the judged tree. `decide` names every file it wrote, moved (the origin `deleted`, the copy by its digest), restored or removed; the `archive` record the intake sources it moved; `init` what it wrote and moved. Digests are taken over line-ending-normalised content, so a checkout's line endings are not an edit. Any other bytes are judged as before: a hand edit fails as outside the envelope. |
| Structural artifacts | `docs/decisions/DEC-*.md`, and `routing.yaml`, `spec-delta.md`, `slices/*.md` and `tasks/*.md` of a Change pass, even inside the envelope, only when their bytes are ones a record vouches for: the Artifact Writer's `write` record or `decide`. A hand-written file fails with the `deltafuse artifact write` command to use (roadmap item 1). The capability catalog passes when its bytes are a record's, or when every entry that differs from the base is vouched for by its own key (`docs/spec/_capabilities.yaml#<domain>.<name>`: `capability propose --change`, the activation in `decide --spec`) and nothing else changed but a new domain node - two branches that each proposed a capability merge into a catalog no single record matches. |
| Human decisions | What `deltafuse decide` writes - a task cancelled or reopened, a Verify gap or an accepted specification sent back, a Change closed, a Decision answered - is one `decide` record of the Change (a Decision without a Change: a product-level record) naming every byte of that act, so it passes before anyone commits it (Core writes, above). `decide` still says to commit these changes before the next step. |
| Interpreter caches | Exempt only where a cache lies: `__pycache__/<name>.pyc`, and pytest's own files in `.pytest_cache/` (`README.md`, `.gitignore`, `CACHEDIR.TAG`, `v/**`). Running the Red and Green tests writes them, and the Worker cannot avoid it. Any other file under those directories, and a `*.pyc` elsewhere, is judged. |
| Git-ignored files | Untracked files git ignores are judged when they lie in a code root, and `.gitignore` is judged like any file, so an ignore rule hides nothing. A directory git ignores as a whole (`target/`, `node_modules/`) is build output and is not listed. Build output that is not ignored is an orphan: the human adds it to `.gitignore`. |
| Task `forbidden_paths` | In Declare and Implement a task's `forbidden_paths` narrow its test and product scope only. The Change's own files (its `evidence/**`, `coverage.yaml`, `change.yaml`) stay in the envelope: `deltafuse evidence` writes there, and a task forbidding `docs/**` must not turn that into a violation. |

Record digests are not keyed: the guard proves a record has the shape the Core writes, not that the Core wrote it - anyone can recompute an unkeyed digest. The chain catches accidents - a record lost or reordered in a bad merge, a hand edit, a record of another Change - not a forger; the Worker errs, it does not attack. A hand-made record can vouch for a hand-written file. A clean `git merge` runs no `pre-commit` hook, so what a merge brings in is judged by the CI leash job, not locally. See [What the Core does not stop](../core-and-worker.md#what-the-core-does-not-stop). Provenance needs a channel the Worker cannot reach: host isolation. The optional Human Gate password guards the `decide` command only; see the roadmap, item 4.

## Host MUST

| Need | Source | MUST |
|---|---|---|
| Write allow-list | `write` | Restrict agent write-tools (ApplyPatch, write, edit) to these globs. MUST NOT invent extra globs. |
| No envelope + `leash: enforce` | `write` is empty | No ready Worker step (Human Gate, blocked, or `halt.kind: done`). MUST NOT enable product globs (`src/**`, `tests/**`, ops/deploy). `docs/spec/**` after `project.baseline: accepted` is the same. Wait / inspect is allowed. |
| Halt + envelope | `halt.kind` `decision` or `spec` | Envelope is null. MUST NOT open product-code writes while the Human Gate buttons are showing. |
| Host cannot cut tools | `/run` | Still run `deltafuse leash` at the product root before leaving the step. That is not a substitute for the git hook. |
| Board / buttons | Other repository | Fuse-map UI and Cursor button chrome live outside `src/deltafuse/**`. Pin this schema there. This repo MUST NOT ship that UI. |

## Host MUST NOT

- Enable write tools outside the step's `write`.
- Treat an empty `write` as "write anything" when `workflow.leash` is `enforce`.
- Auto-accept Decisions, spec, merge, or `git push`.
- Implement a Cursor plugin, MCP write-gate, or fuse-map board inside `src/deltafuse/**`.

## Example (Analyze)

```json
{
  "step": "analyze",
  "change": "CHG-001-example",
  "task": null,
  "write": [
    "docs/changes/CHG-001-example/routing.yaml",
    "docs/changes/CHG-001-example/analysis.md",
    "docs/changes/CHG-001-example/slices/**",
    "docs/changes/CHG-001-example/coverage.yaml",
    "docs/changes/CHG-001-example/change.yaml"
  ],
  "read": [
    "docs/changes/*/request.md",
    "docs/changes/*/change.yaml",
    "docs/spec/**",
    "docs/decisions/**",
    ".deltafuse/**"
  ]
}
```
