# Write envelope (DeltaFuse ↔ leash / host)

[**English**](leash.md) | [Русский](leash.ru.md)

Machine schema: [leash.schema.yaml](leash.schema.yaml) (contract v1).

This is the **producer-canonical** write envelope. `deltafuse leash`, a git hook, or a host pins the same schema. It is not a product artifact schema; the installer must not copy `docs/contracts/**` into a product.

Producer: `deltafuse next --json` (`deltafuse.core.protocol.next_payload`). Since 3.4 (`schema_version: 2`) the envelope is not a nested `envelope` object: it is the answer's `step`, `change`, `read` and `write` (the task is `requirement.unit`), and this schema validates those fields. Guard: `deltafuse leash`. Core does not draw UI and does not `git push`.

The envelope is either those fields with a non-empty `write`, validating against this schema, or absent: `write` is empty when there is no ready Worker step (Human Gate, blocked, or `halt.kind: done`).

Since 3.4 (П2) the guard does not rebuild from git which step could write a path. A Change's **write set** is computed by the Core when Decompose closes and kept in its `decomposed` record; the **scope** of a diff is its result against the write sets of the Changes that acted in it, plus what a record of the Core vouches for - the human's **allowance** among them; the **phases** are judged at each gate by the difference of manifests since the step began, without git. Squash, revert, stash, rebase and commits mid-Change change no verdict.

## Roles

| Party | Where | Duty |
|---|---|---|
| Producer | DeltaFuse Core | Emit `step`, `change`, `read`, `write` that validate when a Worker step is selected. Own `write[]`. |
| Guard | `deltafuse leash`, the hook, CI, `<gate>.scope` and `<gate>.phase` | Judge the result of a diff against the write sets, and each step's writes at its gate. No product writes. |
| Check | `deltafuse check`, CI (`deltafuse-check.yml`), `next` (`product.check`) | Judge the state of the tree after a merge against what the closed Changes pinned (accepted sections, frozen tests, the requirements they guard, one directory per id) and run the whole suite. Not a diff: who wrote what is the leash's. |
| Host | Cursor, IDE, fuse-map | MUST restrict write tools to the `write` of `next --json`. MUST NOT invent extra globs. Fuse-map UI and Cursor buttons live outside `src/deltafuse/**`. |
| Worker | LLM or human | Write only inside `write[]`. Does not choose the envelope. |

## Transport

```text
deltafuse next <product-root> --json
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py --file docs/changes/CHG-001/request.md
deltafuse leash <change-dir>                      # the working tree, that Change acting (as at its gate)
deltafuse leash <product-root> --base B --head H  # CI: B...H
deltafuse decide <product-root> --allow README.md --note "<why>"       # the human's allowance
deltafuse decide <change-dir> --plan --status accepted|rejected --note "<why>"
```

| Rule | MUST |
|---|---|
| Ready Worker step | `halt` is JSON `null`, the envelope fields validate, `write` is non-empty. |
| Human Gate / nothing to run | `write` is empty. The host enables no write tool. |
| Write set | When Decompose closes the Core computes the Change's **write set** and keeps it in the `decomposed` gate record (`act.write_set`): the `allowed_paths` of the live tasks without what the same task forbids (`paths`; `forbidden` what a task forbids and no live task names literally), the code roots' test side (`tests`: a path under a code root is in the set when it is a test), and the specification files Specify changed (`spec`: the difference of `tree.spec` of the `intake` and `specified` records). `unowned` names the entries no capability owns by its `code_roots`, for the human. The Change's own directory is always in it. Before that record the set is the *initial* one: the Change's directory and `docs/spec/**`. The set changes only by a human verdict that voids the `decomposed` record (`decide --gap ... reopened`, `decide --plan --status rejected`); a task file edited afterwards opens nothing. The manifest's `code` section of a Change holds the set's files outside the code roots (`pom.xml`), so the declared copies restore them. |
| What is judged | The **result**, never the commits on the way. The hook (`pre-commit`, and `pre-merge-commit` for the commit of a clean `git merge`) judges the index against the merge-base of the main branch with HEAD; CI judges `--base B --head H` (`B...H`, without the working tree's untracked files); `done` and `deltafuse leash <root>` the working tree, its untracked files and the git-ignored files in the code roots against the same merge-base. A commit mid-Change, `git revert`, `stash`, squash, rebase or one commit per Change changes no verdict. Paths are read raw (non-ASCII names) and without rename detection (a move shows its deletion). |
| Base of the hook | The main branch is `workflow.base_branch` (the human's setting), else what `refs/remotes/origin/HEAD` names, else `main` or `master`, whichever exists; with none known the diff since HEAD is judged and the payload's `note` says so. During a merge (`MERGE_HEAD`) the base is the newest of the merge-bases with HEAD and with each head being merged. On the main branch itself the merge-base is HEAD: the uncommitted is judged. When that commit has no `.deltafuse/lock.yaml` - a branch that adopts DeltaFuse while the main branch has none - the base is the first commit on the first-parent line from it to HEAD that carries the pin (the commit that installed DeltaFuse on the branch), and the payload's `note` says so; a CI range whose merge-base has no pin is judged from that commit too, unless it is the range's head. What a merge of a branch without DeltaFuse brings in is then judged like any change: it needs a Change or an allowance. |
| Scope | Each changed path, in order: the Core's records (below); removing the pin; the Core-owned files; the exempt paths, and `docs/spec/**` while `project.baseline` is `draft`; bytes (or a removal) a record of the Core vouches for (the Writer, `decide`, `init`, the human's allowance), a structural artifact still asked whether its bytes are the Writer's; the capability catalog by its records; a path in the standing write set of a Change that **acted in the diff** - a file of its directory is in the diff (new, grown, moved to the archive: the live directory it left is its own too), or it is the Change whose gate `done` records, or the one `deltafuse leash <change-dir>` names. Anything else fails: `'<path>' is in the write set of no Change of this diff` with the allowance to ask for. A path in the set of a live Change that did not act fails with "commit the Change's directory together with its code". |
| Allowance | `deltafuse decide <product-root> --allow <path>... --note "<why>"` is the human's verdict for files changed outside any Change: one product-level `allow` record (`.deltafuse/receipts/`, `by: human`, the Human Gate password when set) with each file's bytes or its removal. A directory is expanded to its files; a glob, the pin, a Core-owned file and the Core's records are refused. It covers the scope (hook, CI, `done`), the phases and the guard of the human's settings while the bytes stay the same; other bytes need a new allowance. The human commits the record with the files (`git add -f` where `.deltafuse/` is not tracked). It replaces `git commit --no-verify` for a human's own commit, which CI does not forgive. |
| Phases at gates | Every gate ends with `<gate>.phase` and `<gate>.scope`, judged once every other requirement holds - at the moment the gate is recorded; between gates only the scope is judged. The phase takes the `tree` of the step's boundary record (the last `gate` record, or a `decide` record that voids gates), the manifest now, and judges what changed among the paths of the Change's own standing set and directory - no git, so it works before the first commit and with any history. Allowed: `intake` - `request.md`, `change.yaml`; `analyzed` - `routing.yaml`, `analysis.md`, `slices/**`; `specified` - `docs/spec/**`, `spec-delta.md`; `decomposed` - `tasks/**`; `declared` - the set's code (tests and the stubs its tasks name), `evidence/red/**`, a docs/ops task's `checks/**`; `implemented` - the set's code, `evidence/green/**`; `converged` - `evidence/verification/**`, no product code. `change.yaml`, `coverage.yaml` and the whole suite's records the Core writes (`evidence/suite/**`) are allowed everywhere (the journal, `manifests/` and `snapshots/` are not in the manifest). Bytes a record of the Core vouches for are not judged; while `project.baseline` is `draft` the specification is not either. Paths of another Change's set are its gates' to judge, paths in no set the scope's. |
| Evidence `changed_paths` | The Core computes them from the manifests too: the paths of the Change's own set changed since the step's boundary record. A test committed mid-Declare is still the Red's; Specify's accepted specification is not. No gate judges `changed_paths` against a step any more: the phases judge the tree. |
| Owning code | `decomposed.ownership`: an entry of the set's `paths` that reaches into the `code_roots` of a capability this Change does not route as primary, and lies wholly inside no primary one's, is refused by name (a glob wider than the primary root, `src/**`, among them). Related capabilities are read only; tests are not judged; an entry no capability owns is allowed and named in `unowned`; a catalog without `code_roots` refuses nothing. |
| Plan | With `plan` in `workflow.human_gates` (the human's setting; default `[spec]`), `decomposed.plan` stops Decompose for the human after its `done`: the halt `plan` shows the set (`paths`, `unowned`, `tests`, `spec`). `deltafuse decide <change-dir> --plan --status accepted` records the verdict on the set's digest and the gates that now hold; a set that changes after it is no longer the one accepted. `--status rejected --note "<why>"` voids from `decomposed` - Decompose again, the note in its instruction - also without the `plan` gate. Two live Changes whose sets share a path get a warning at `decomposed` (`act.write_set_overlaps`), not a refusal. |
| What is exempt | `.deltafuse/**` (the product-level records, the lock, the config and the 3.3 journal names keep their own guards), `docs/intake/**`, `AGENTS.md`, `docs/archive/**` (the archive of closed Changes and the intake sources Intake moves there), `docs/spec/**` while `project.baseline` is `draft`, and interpreter caches where a cache lies (below). Nothing else: `README.md` by name, `CHANGELOG.md`, `.gitignore`, `pom.xml` are judged like any file - in a set, or with an allowance. |
| Paths | One normal form: relative to the product root, `/`, no `.`/`..`/empty segment, no drive. `--file` resolves what was typed (an absolute path inside the product, `..`) and refuses a path that leaves the product; it judges the files named against the working tree, also without git. A task's `allowed_paths` and `forbidden_paths` MUST already be in that form: the decomposed gate and the Writer refuse anything else. |
| Archived Change | Closing a Change (`done` after `converged`, `decide --close`) moves it to `docs/archive/changes/`; its `archive` record names the directory it left (`from`). An archived Change is closed: a write to a file of a Change that was archived at the base fails (FW-11). A Change archived in the judged diff acted in it: its set covers its live directory's removal, and its records missing there are a move, not a deletion, when the archive holds them. |
| Repository layout | The product root MUST be the root of its git repository (or have no git). In a subdirectory of a repository `deltafuse init` and `deltafuse leash` refuse, and a gate records `leash not checked` with the reason. A monorepo layout is a roadmap item. |
| Pinned Core | The hook and `deltafuse leash` (every mode) refuse, exit `2`, when the running Core is not the one `.deltafuse/lock.yaml` pins or the config asks for another framework than the lock holds: a diff is not judged by another Core's rules. |
| First commit | The hook lets a commit with no parent through, and the commit or range that installs DeltaFuse - its base has no `.deltafuse/lock.yaml` and no commit after the base up to HEAD (the range's head) carries one: there is nothing to judge it against. Every later commit is judged, on a branch whose main branch has no DeltaFuse too (from the install commit, above). |
| Missing hook | Hooks are not cloned, and `core.hooksPath` set after `init` moves git away from the installed hook. `deltafuse leash` (`warnings` in the JSON, and stderr in both modes), `deltafuse next` (`warnings` in the `--json` snapshot, stderr with `--human`) and `validate-layout` (stderr, not an error) say when the leash is on and no hook runs it - neither `pre-commit` nor, for merges, `pre-merge-commit` (a clone installed by 3.4.0 has only the first); `deltafuse init` installs them. Not in CI (`CI` set). When a diff is not judged at all (the first commit, a base without DeltaFuse), the payload carries `note`, `skipped` is true and the text mode prints `leash: not judged: <note>`. |
| `leash` side effects | Zero product writes. Diagnostics on stderr unless `--json`. |
| `workflow.leash` | Fresh `init` writes `advisory`. `off`: no hook, and no gate judges the phase or the scope. `advisory`: same violations, exit `0` (the hook does not block the commit); a gate is recorded and its record keeps what was found (`act.leash`). `enforce`: `<gate>.phase` and `<gate>.scope` refuse, and `done` records no gate while a path is outside. A product with no git or no commit cannot be scoped: the gate records `act.leash` with `checked: false` and the reason, and the phase is judged all the same. A missing key, or a value that is no mode, is `enforce` for every reader. `enforce` and `advisory` install a local `pre-commit` that runs `deltafuse leash`, and the same script as `pre-merge-commit` (a clean `git merge` runs that hook, not `pre-commit`), in git's own hook directory (`core.hooksPath` when it points inside the repository or its git directory; a shared hooks directory outside it gets a message on how to call `.deltafuse/hooks/pre-commit` from both instead). A foreign hook under either name is left alone with the same message. The hook MUST NOT `git push`. |
| Mode and roots of a verdict | A diff is judged with the mode and code roots of the base's `.deltafuse/config.yaml`; a stricter mode in the judged or working tree applies at once. A diff that relaxes `workflow.leash` or changes `workflow.code_roots`, `workflow.tests`, `workflow.base_branch`, `workflow.human_gates` or `context.*` fails unless an allowance (or `init`'s record) vouches for the config's bytes: these are the human's settings, and the refusal names the allowance. An `init` record vouches for a path only over what it saw there before it wrote (`act.was`: the digest, or `deleted`), when the base of the diff holds those bytes or another record vouches for them (an allowance, then `init`): an edit lying on the disk before `init --force` is not `init`'s, and a record without `was` vouches for nothing. `init` keeps the hook while the committed mode is stricter than the one on the disk. Evidence and the gates read them as committed (HEAD), not as an uncommitted edit leaves them. |
| Halt + envelope | When `halt` is an object (`decision`, `spec`, `plan`, `blocked`), `write` is empty. Product-code write tools MUST stay off while those buttons are showing. |
| Core records (DF3-007) | The Core's records are judged before anything else: a Change's `receipts.jsonl` (live or archived) passes only when the journal at the base is a prefix of it (records unchanged, also across the move to the archive, whose `from` names where it was) and its chain is intact - `seq` from 1 without a gap, each `prev` the digest of the record before, each `digest` its own, every record of that Change. A file in a Change's `manifests/` passes only when it rebuilds, along its `base` chain, to the manifest its name says; one in `snapshots/` only when its name is the digest of its content. A product-level record (`.deltafuse/receipts/<ts>-<digest12>.json`) is only ever added. The 3.3 journal names (`.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`) are the Core's: only the removal `init --force` records passes. `.deltafuse/gate-password.yaml` and `.deltafuse/bench.yaml` never belong in a Worker diff. |
| Structural artifacts | `docs/decisions/DEC-*.md`, and `routing.yaml`, `spec-delta.md`, `slices/*.md` and `tasks/*.md` of a Change pass, even inside a write set, only when their bytes are ones a record vouches for: the Artifact Writer's `write` record or `decide`. A hand-written file fails with the `deltafuse artifact write` command to use. The capability catalog passes when its bytes are a record's, or when every entry that differs from the base is vouched for by its own key (`capability propose --change`, the activation in `decide --spec`) and nothing else changed but a new domain node. |
| Interpreter caches | Exempt only where a cache lies: `__pycache__/<name>.pyc`, and pytest's own files in `.pytest_cache/` (`README.md`, `.gitignore`, `CACHEDIR.TAG`, `v/**`). Any other file under those directories, and a `*.pyc` elsewhere, is judged. |
| Git-ignored files | Untracked files git ignores are judged when they lie in a code root, and `.gitignore` is judged like any file, so an ignore rule hides nothing. A directory git ignores as a whole (`target/`, `node_modules/`) is build output and is not listed. |
| Host envelope | `write` of `next --json` is the step's phase within the write set: for Declare and Implement the task's `allowed_paths` that the standing set holds, the test side, and the Change's own files; before Decompose closes no product code at all. The host restricts write tools to it; the Core's own verdict is the phases and the scope at the gate. |

Record digests are not keyed: the guard proves a record has the shape the Core writes, not that the Core wrote it - anyone can recompute an unkeyed digest. The chain catches accidents - a record lost or reordered in a bad merge, a hand edit, a record of another Change - not a forger; the Worker errs, it does not attack. A hand-made record can vouch for a hand-written file, and a Worker can write an allowance record itself where no Human Gate password is set. A clean `git merge` runs `pre-merge-commit`, not `pre-commit`; since 3.4.1 `init` installs the leash under both names, so a merge commit is judged locally as well (a merge with a conflict is committed by `git commit`, through `pre-commit`). `--no-verify` skips either hook; the CI leash job judges the range all the same. See [What the Core does not stop](../core-and-worker.md#what-the-core-does-not-stop). Provenance needs a channel the Worker cannot reach: host isolation. The optional Human Gate password guards the `decide` command only; see the roadmap, item 4.

## Beside the leash: `deltafuse check`

The leash judges the difference of a range: who wrote what. `deltafuse check <product-root> [--base <rev>] [--ci] [--json]` (3.4 П6) judges the state of the tree after a merge: the sections the human accepted, the tests the closed Changes froze, the requirements they guard and one directory per id stand until an act of the human that saw them replaces them (`over`), and the whole suite passes by `workflow.tests`. Exit 0 green, 1 findings, 2 cannot judge. CI runs it in its own workflow, `deltafuse-check.yml`; locally a red check writes the intake `docs/intake/check-*.md`, and `next` proposes a bugfix Change for it.

## Host MUST

| Need | Source | MUST |
|---|---|---|
| Write allow-list | `write` | Restrict agent write-tools (ApplyPatch, write, edit) to these globs. MUST NOT invent extra globs. |
| No envelope + `leash: enforce` | `write` is empty | No ready Worker step (Human Gate, blocked, or `halt.kind: done`). MUST NOT enable product globs (`src/**`, `tests/**`, ops/deploy). `docs/spec/**` after `project.baseline: accepted` is the same. Wait / inspect is allowed. |
| Halt + envelope | `halt.kind` `decision` or `spec` | Envelope is null. MUST NOT open product-code writes while the Human Gate buttons are showing. |
| Host cannot cut tools | `/run` | Still run `deltafuse leash <change-dir>` before leaving the step; `done` judges the phase and the scope at the gate. That is not a substitute for the git hook. |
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
