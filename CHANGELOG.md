# Changelog

All notable changes to the DeltaFuse framework will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.4.1] - 2026-11-28

Two leash fixes found when three services moved to 3.4.0. A branch that adopts DeltaFuse while its main
branch has none was judged by nothing, and a clean merge was committed unjudged. Nothing to migrate: run
`deltafuse init <product-root>` in each clone so the `pre-merge-commit` hook is installed.

### Fixed

- **A branch that adopts DeltaFuse while the main branch has none is judged again** (a 3.4 regression, found on
  three services that keep DeltaFuse on a branch of their own). The hook, `done` and `deltafuse leash <root>` judge
  from the merge-base with the main branch; that commit had no `.deltafuse/lock.yaml`, so every commit of the branch
  read as the one that installs DeltaFuse and nothing was judged under `enforce` (3.3.14 judged from HEAD). When the
  merge-base has no pin, the base is now the first commit on the first-parent line from it to HEAD that carries the
  pin - the commit that installed DeltaFuse on the branch - and the payload's `note` says so; a CI range
  (`--base/--head`) whose merge-base has no pin is judged from that commit too. Only the commit (or range) that
  installs DeltaFuse is still not judged. What a merge of a branch without DeltaFuse brings into such a branch is
  judged like any change: a Change or an allowance (`deltafuse decide <root> --allow`).
- **A clean `git merge` is judged by the leash.** `init` installed only a `pre-commit` hook, and a clean merge runs
  `pre-merge-commit` instead, so what it brought in was committed unjudged. `init` (and `init.sh`, `init.ps1`) now
  installs the same script as `pre-merge-commit`, with the same interpreter rule, the same treatment of a foreign
  hook and the same removal under `leash: off`. `deltafuse leash`, `next` and `validate-layout` warn about a clone
  that has `pre-commit` only (installed by 3.4.0): run `deltafuse init <product-root>` there.

## [3.4.0] - 2026-11-27

An audit of the idea behind 3.3 found that the Core stored what it could compute and asked the Worker to name what
it already knew; the 3.3.13 fixes that did not hold had trusted a field the Worker writes or a human's record no
later event voided. 3.4 rebuilds the Core on its own facts. The Core computes the state of a Change, its tasks and
slices from the receipts the Change keeps; nothing stores a status. Every gate is one table of requirements, each
owned by the Worker, the human or the Core, and `next` names the first one not met. A Change is one model, defined
once, from which the Writer's checks, the schemas and the forms are made. The human's verdict is one record that
names its subject and voids what rested on it. The leash and the proof are facts of the Core: the write set it
computes at Decompose, judged against the final diff, and the test runs it builds from the human's templates and
reads from the runner's reports. This is a hard switch with no compatibility layer; see
[Upgrading a product](#upgrading-a-product-hard-switch).

### Changed

- **State is computed from receipts.** Each Change keeps its own journal, `docs/changes/<dir>/receipts.jsonl`: every
  gate, step `done`, Writer write, `decide`, `return` and the archive, chained by `seq`/`prev`/`digest`, with the
  `manifests/` and `snapshots/` the records name. It goes to the archive with the Change, so two branches with a
  Change each merge without a conflict. No Change, task, slice or spec-delta stores a status; a `status` written by
  hand is a schema error. A verdict on a Decision without a Change, the human's allowance and `init` are files of
  their own in `.deltafuse/receipts/` - commit them (`git add -f` where `.deltafuse/` is excluded).
- **Every gate is a table of requirements, and `next` names the first one not met.** A requirement has an owner -
  `worker`, `human` or `core` - and every gate records the manifest of the code, the specification and the Change
  (`tree`). `deltafuse next --json` is schema 2: one selected `requirement {id, owner, unit}` with its
  `instruction`, `errors`, and `read`, `write` and `do` commands as data, a `form` when it writes a kind, and the
  other Changes under `waiting`. Exit 0 is the Worker's work or done, 1 a human's halt, 2 an unreadable product.
  `next <change> --explain` shows every gate's requirements. The Worker protocol is written once, in `/run` and the
  product's AGENTS.md; the step skills no longer name lifecycle commands. The gate after Declare is `declared`.
- **One Change model; the Writer writes a file and a record.** Every kind the Worker writes is defined once in
  `core/model.py` - its place, the step that owns it, each field's type, owner and instruction - and the Worker
  schemas, the Writer contract's field table, the refusals and the forms are made from it. `deltafuse artifact
  write` replaces one file and appends one `write` record; the same bytes are a no-op, a cut write is finished by
  running it again, and a file edited by hand takes only a whole write. Exit 0 written or no-op, 1 refused with the
  kind's form and the errors by field path, 2 cannot run.
- **The Writer checks the whole Change when it writes**: every request claim routed exactly once, capabilities from
  the catalogue, a slice under a routed primary capability, task links that exist and form no cycle, specification
  files that exist. Each kind is written only while its step is open - routing, slices and change.yaml until
  `analyzed`, spec-delta until `specified`, tasks until `decomposed` - and the refusal names the human's way back.
  Routing is thus fixed before Decompose, where rewriting it passed the ownership check.
- **Intake writes claims as typed input** (`--kind request`, `[{kind, text}]`). The Core numbers them `CR-NNN` in
  request.md's frontmatter, and `sources` replaces change.yaml's `source.intake_refs`. A slice is named by its
  primary capability (`slices/<capability>.md`) and its claims are computed; a task names `slice: <capability>`.
  spec-delta.md is prose, one `## <capability>` section per slice.
- **The Core computes the specification difference.** `deltafuse new` records its base from the product's `HEAD`
  (from the disk without git); an edit after `new`, or one left uncommitted before it, is the Change's difference.
  The human's acceptance holds the difference and the cited sections; `decide --allow` on a specification file
  makes its text the new base.
- **Specify runs for every Change, and the human is asked only when it matters**: when the difference is not empty,
  when a request claim of kind `expectation` stands over an empty difference (the halt names the claims and offers
  "requirements unchanged" or a return to Specify), or while a `return --to specify` stands. The `spec` halt carries
  `covers`: the difference and the cited sections.
- **`intent` is a label.** No gate reads it. `deltafuse new --intent <intent>` sets it, it is writable until Analyze
  closes, and the board card shows it (`board --json` `intent`).
- **The human's verdict is one record.** Every `decide` and `return` record carries `subject`, `decision`, `note`,
  `was` (the subject as the human saw it) and `who` (from git config, else the OS user: an attribution, not an
  authentication; it lands in committed journals). A later verdict voids the gates that rested on its subject.
- **The reason reaches the Worker, and a repeat is refused.** The human's note, a Decision's answer or a dismissal
  goes into the step's instruction, and proposing again what the human returned is refused (`<gate>.changed`). A
  Decision is answered with `decide --decision <id> --note "<answer>"` (the note is required, and `answer` is written
  to its frontmatter); a Decision may also be `rejected`.
- **Verify writes nothing.** `converged` is computed by the Core; Verify says `done` (`converged.done`) or raises an
  issue. verification.md and its `- Outcome:` lines are no longer read.
- **The leash judges the final diff against each Change's write set**, which the Core computes when Decompose
  closes. The pre-commit hook judges the index against the merge-base with the main branch (`workflow.base_branch`,
  else `origin/HEAD`, else `main`/`master`); CI judges `base...head` without the working tree's untracked files.
  `deltafuse leash --json` returns `base` and `changes` instead of `envelope`, and `deltafuse leash <change-dir>`
  judges with that Change acting.
- **Every gate checks what its step changed.** `<gate>.phase` compares the manifests since the step began, without
  git, and `<gate>.scope` follows it; under `advisory` the findings go into `act.leash`. Evidence `changed_paths`
  come from the manifests, so a test committed mid-Declare is still part of Red.
- **Ownership is checked at Decompose.** `decomposed.ownership` refuses a task path in a capability's code that the
  Change does not route as primary, and lists files no capability owns as `unowned`.
- **The Core builds and runs every test command** from the human's `workflow.tests`: `kind` (`maven`, `gradle` or
  `pytest`), `suite`, `select` with one `{tests}`, and optional `report`, `timeout` and `check`. The Worker passes no
  command: `deltafuse evidence <change> --phase red|green|suite [--task <id>]`. Evidence is schema 4 only, and in a
  Maven reactor a test id carries its module (`core/demo.X::m`).
- **Red and Green are read from the runner's JUnit XML.** Red is a failure on an assertion or an exception whose top
  project frame is product code; any other failure, a test that did not run and an absent test are refused, naming
  `path:line`. Green runs the frozen Red tests alone and must change a product file in the task's `allowed_paths`.
- **The whole suite runs once per manifest** - at `decomposed` (the baseline), `implemented` and `converged` - and
  `--phase suite` runs it on request. Frozen Reds of tasks that have no Green yet, also another Change's, are
  expected; a Change's own Red that is not green holds its `implemented`. Running the suite again on the baseline
  tree keeps the baseline record.
- **Tests that existed before a Change are frozen** by the baseline run (Python per test, JVM per file). A changed
  one stops `implemented.suite` and `converged.suite` unless a task names its file, which puts the plan in front of
  the human (`existing_tests`).
- **Coverage is by section.** Each section the Change adds or modifies needs a live task with `requirement_delta:
  changes` that cites it (`decomposed.delta`); coverage.yaml lists `sections` and no claim status.
- **The Core gives the Change its id.** `deltafuse new <product-root> --title "<title>"` prints
  `CHG-<yyyymmdd>-<words>-<4 hex>` (Cyrillic transliterated by GOST 7.79-2000 B) and the path; a positional id is an
  error. The archive is `docs/archive/changes/<id>/`; earlier `<date>-<id>` archives stay and are read by
  change.yaml's id.
- **Halt contract v2**: `$id` `.../halt/v2`, a choice's `command` may be `deltafuse decide ...` or `deltafuse
  return ...`, choice ids are stable, and `plan` is a new kind. **`board --json` is schema 2**: columns `opened` and
  the seven gates; a card has `column`, `gate`, `closed` and `intent`, and no `status`.
- **One pin check.** `validate-layout`, the Writer, the gates, `next`, `done`, `evidence`, `new`, `check` and the
  leash ask the same question; the Writer now also refuses where config and lock disagree. `lock.yaml` is the pin
  only - `schema_version` and `framework`.
- The Analyze name-family rule is a warning in the `spec` halt, not an `analyzed` requirement. `deltafuse
  capability propose` requires `--change <change-dir>`, so two branches' proposals merge.

### Added

- **`deltafuse done <change> [--json]`** ends the Worker's step: it records the step and each gate whose
  requirements hold, and closes a converged Change to the archive. It never takes a gate name or a status.
- **`deltafuse return <change> --to intake|analyze|specify|decompose|declare|implement [--task <id>] --note
  "<why>"`** sends a Change back from any gate before `converged`. Nothing is moved, and a Red or Green taken before
  a return that names its task no longer counts.
- **`deltafuse issue <change> [--task <id>] --note "<what is wrong>"`** raises the Worker's problem for the human.
  `next` halts on it (`open.issues`) until a return, a cancel, `decide --dismiss <seq> --note` or a close; refusals
  point the Worker to `issue`, never to the human's command.
- **`deltafuse check <product-root> [--base <rev>] [--ci] [--json]`** judges after a merge what the closed Changes
  pinned and runs the whole suite once; exit 0 green, 1 findings, 2 cannot judge. It checks that each accepted
  section has one head and the disk holds its text, that frozen tests are in place and pass unless an act that saw
  the freeze changed the file, the requirements those tests guard, one directory per Change id, intact journals, and
  the rest of the suite. A red frozen test, a duplicate id or an accepted section merged from two edits was seen by
  nobody before.
  - `decide --spec --status accepted` and `decide --allow` record what they saw (`act.over`): the acts on each
    section and the freezes in each file. The human clears a red section with an allowance of the merged file or a
    Change that changes the section.
  - Locally a red check writes `docs/intake/check-<date>-<head>.md`. While the tree has no check record, `next` asks
    for `deltafuse check` (`product.check`) and proposes `new --intent bugfix` for the intake; that bugfix's baseline
    expects the tests the intake names. Closing a converged Change records the check itself when its suite ran on
    that tree.
  - `init` installs `.github/workflows/deltafuse-check.yml` (`check --ci` on pull requests and pushes). The leash
    workflow template no longer runs `pytest`.
- **`deltafuse decide <product-root> --allow <path>... --note "<why>"`**: the human's allowance, with a receipt, for
  files changed outside any Change. It replaces `git commit --no-verify`, and CI accepts it, also for changes to the
  human's settings.
- **An optional `plan` Human Gate** (`workflow.human_gates: [spec, plan]`) with halt kind `plan`, accepted with
  `deltafuse decide <change-dir> --plan --status accepted --note "<why>"`; `deltafuse return --to decompose` sends
  the plan back.
- **Changes that keep behaviour.** `requirement_delta: preserves` covers refactorings and dependency or build
  updates: the task has no Red and no Green, lists product paths and no test, and keeps a cited requirement.
  `implemented.preserves` checks that the product changed since `decomposed` and the existing tests did not, and the
  whole suite runs before and after. A refactoring that changes no section and states no `expectation` reaches the
  archive without the human.

### Removed

- `deltafuse advance`, `state`, `check-gate`, `coverage` and `archive`, and `next --step` / `--list`; `done
  --blocked`.
- `decide --spec --status rejected`, `decide --plan --status rejected`, `decide --task ... reopened` and `--gap`:
  they are `deltafuse return`. `reopened/` is gone.
- `workflow.test_commands` and `workflow.evidence_timeout`, the `--changed-path` and `--timeout` options, the
  regression phase and `evidence/verification/run.yaml`, and the private-access check.
- The shared `.deltafuse/transitions.jsonl`, `gate-journal.jsonl` and `journal-head`, the Writer's
  `.deltafuse/receipts/tx-*.json` and its transaction journal `.deltafuse/journal/`, and the integrity profiles
  other than `local`.
- Fields that no gate needed: risk, analysis, framework, policies, confidence, a slice's title, a task's
  kind/design_ref/context_budget/forbidden_paths, a Decision's kind/owner/date/affects/supersedes, the Writer's
  `target`, `request_id` and `canonicalize_metadata`, `O1`/`E1` claim ids, change.yaml's index,
  `intake.spec_clean`, `act.intent`, `act.skipped` and the evidence field `spec_status`.
- The configuration keys that did nothing: `paths`, `workflow.auto_accept_decisions`, `workflow.integrity_profile`,
  `workflow.call_width`, `workflow.schema_version` and `project.capability_catalog`. `validate-config` refuses them
  as unknown keys.
- `docs/testing-strategy.md` (the test strategy is tests/README.md); the documents no longer describe a typed Delta
  or verification.md. For code that imports the Core: the hook is `deltafuse.core.hook`, `task_envelope_errors` and
  `unreachable_green_errors` moved to `deltafuse.core.writeset`, and `runners.py`, `red_cause.py`, `test_graph.py`
  and the helpers only tests used are gone.

### Fixed

- **Commits mid-Change no longer change the leash's verdict**, nor do revert, stash, squash or rebase. A human's
  commit of a file outside every envelope (README, `pom.xml`, `.gitignore`) blocked the step for good; the human
  now allows it with `decide --allow`.
- **Upgrading a product under `leash: enforce` no longer needs `--no-verify`**: the upgrade commit passes the hook
  by the `init` record.
- **An upgrade no longer launders an edit.** The `init` record vouched for the whole bytes of the files it watched,
  so an edit of `.deltafuse/config.yaml` lying on the disk before `init --force` (`code_roots`, `leash: off`)
  passed the hook and CI. The record now holds `was`, each path as `init --force` found it, and vouches for a path
  only when the base of the commit or CI range holds those bytes or another record vouches for them; the refusal
  names `decide --allow`. `init` keeps the pre-commit hook while the committed leash mode is stricter than the one
  on the disk.
- **A Writer's Decision no longer refuses Red**, and **`decide --allow` no longer waits for the next second**.
- **The queue and the gate agree**: the dead end from `normalized` to `analyzed` is gone.
- **The clone's own state is git-ignored**: the mutation lock is `.deltafuse/tmp/locks/mutation.lock` and the bench
  journal `.deltafuse/tmp/bench-journal.jsonl`, so a commit made while a command runs no longer takes them.

### Upgrading a product (hard switch)

A 3.4 Core refuses a product that still has the 3.3 journals and names `deltafuse init <product-root> --force`.

- **Close the live Changes first.** `init --force` refuses while any Change is in `docs/changes/` or the 3.3
  Writer left a transaction open. With the 3.3 Core the product pins, finish each Change and `deltafuse archive` it,
  or have the human close it (`decide <change-dir> --close --status rejected|superseded --note "<why>"`, then
  `deltafuse archive`); open it again on 3.4. A Change opened before 3.4 has no difference base and no journal of
  its own.
- **`deltafuse init <product-root> --force`** then, judging everything before it writes anything:
  - translates `workflow.test_commands` with one Maven, Gradle or pytest command into `workflow.tests`; otherwise
    it stops and prints the block for the human to write;
  - strips the dead keys from config.yaml line by line, leaving every other line and comment, and writes the lock
    as the pin only;
  - moves `.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`, `receipts/tx-*.json` and
    `snapshots/` byte for byte to `docs/archive/legacy-3.3/`, and removes `.deltafuse/journal/`;
  - adds `.github/workflows/deltafuse-check.yml`; an existing leash workflow is not touched;
  - writes an `init` record to `.deltafuse/receipts/` of what it wrote and moved, with what it found (`was`).
    Commit it with the upgrade; the commit passes the enforce hook. An edit of the human's settings made before
    the upgrade needs `deltafuse decide <product-root> --allow .deltafuse/config.yaml`.
- `scripts/init.sh` and `init.ps1` write no `init` record and strip no keys: an upgrade through them under
  `enforce` needs an allowance.
- Archived 3.3 Changes stay as they are: history without a journal of their own.
- **Hosts must change:** read halt contract v2 (`deltafuse return ...` choices, stable choice ids, the `plan` kind),
  `next --json` v2 (the selected requirement, its `do` commands, among them `product.check`'s, and the new exit
  codes) and `board --json` v2; read `leash --json` `base` and `changes`; run the `deltafuse-check.yml` workflow in
  CI. Tools that compare JVM test ids should expect the module prefix. Fuseback 3.4.0 is the pair of this release.

## [3.3.14] - 2026-11-18

The fixes from two Fable 5.2 audit rounds - an audit of 3.3.13 and a second pass that probed the merged fixes - plus
quick fixes from an audit that is still open. Several 3.3.13 fixes were bypassed within a day: a gate trusted a
field the Worker writes, a path list was kept beside `workflow.code_roots`, a human's receipt was not voided by a
later reopen, a fix closed one entry point but not its twin. Gates now check facts the Core computes, one product
layout and one path normaliser serve every reader, and only the human's latest verdict counts. What the Core still
does not stop is listed in [core-and-worker.md](docs/core-and-worker.md#what-the-core-does-not-stop).

### Changed

- **A Change's intent is fixed at Intake.** A feature relabelled `bugfix` through the Writer after Analyze skipped
  the specification Human Gate. `deltafuse state <change-dir> --change --intent <value>` now sets the intent before
  `advance --gate intake`; `artifact write --kind change` no longer takes it, and the gates read it from the intake
  receipt.
- **A Change skips Specify only if it is a bugfix and `docs/spec/**` is unchanged since its Intake.** The intake
  gate records the Core's own digest of the specification (line endings ignored), every gate from `decomposed` on
  asks for the accepted specification or that unchanged tree, and the intake gate of a bugfix refuses an uncommitted
  change under `docs/spec/**`. A bugfix stopped by another Change's accepted specification is offered an exit that
  works: restore the files, or the human closes the Change and opens it again on the specification as it now reads.
- **Accepting a specification binds the text of the requirements it cites.** The receipt covered only spec-delta.md,
  a list of anchors, so a requirement rewritten during Decompose converged as accepted. Every gate from `decomposed`
  on now refuses when a cited section changed, until the text is restored or the human answers again.
- **Only the human's latest verdict on an artifact counts.** An acceptance followed by a gap reopen or a rejection
  is void, even when the file's bytes are restored by hand.
- **Rejecting an accepted specification returns the Change to `analyzed`.** `decide --spec --status rejected` past
  `specified` exited 0 and changed nothing else. Now evidence is archived and slices go back to `draft`; Specify
  proposes again and, once the human accepts, the Core walks the gates the Change had passed. This works under
  `leash: enforce`, also when evidence was recorded again and not committed before the verdict.
- **The human closes a Change from any status before `converged`.** `decide --close --status rejected|superseded`
  works everywhere before `converged` and passes the leash and the hook; `not-reproduced` also from Implement.
  `next` halts with the close command when every task of a Change is closed or an active Change has no step, instead
  of reporting nothing to do.
- **Specify ends by proposing the specification and running `deltafuse next`.** The human's verdict applies the
  `specified` gate; the gate's errors point to `next` and no longer print a `decide` command a Worker could run.
  Accepting the specification also makes active the draft capabilities the Change routes into, with a Core receipt.
- **What the whole suite is stays the human's setting.** Regression and verification accept only additions known to
  keep the suite whole (output, logging, parallelism, offline, lifecycle phases); any other option is refused by
  name - Maven `-f`, `-P`, `-DskipITs`, pytest `--pyargs`, `-o testpaths=`, Gradle `-p` and the like - and a suite
  that needs one is declared by the human in `workflow.test_commands`. `workflow.test_commands`,
  `workflow.evidence_timeout` and `context.*` are read as committed, and the leash refuses a diff that changes them.
- **The leash judges every path that is not explicitly exempt.** `pom.xml`, `conftest.py`, `README.md`,
  `CHANGELOG.md`, `.gitignore` and the CI workflow were never judged; they are product files now. Exempt are only
  `.deltafuse/**` (its own guards stay), `docs/intake/**`, `docs/archive/**`, `AGENTS.md`, `docs/spec/**` while the
  baseline is draft, and real cache files (`__pycache__/<name>.pyc`, pytest's own files in `.pytest_cache/`).
  Git-ignored files inside a code root are judged, and a hand-written `docs/decisions/DEC-*.md` is refused. To let a
  Change write a file outside the code roots, name it in `workflow.code_roots` - a code root may now be one file
  such as `pom.xml`, hashed, guarded and writable by a task that lists it - and in the task's `allowed_paths`.
- **One product layout drives the leash, the Red freeze, stale evidence and the context budget.**
  `workflow.code_roots` (else `src/**` and `tests/**`) decides everywhere: a test is frozen wherever it lives,
  evidence goes stale when any file under the code roots changes, tests included, and Declare opens every root whose
  own directories are test directories (`svc/tests/**`, `app/src/test/**`). `deltafuse evidence` names a dirty file
  outside the code roots and points to `.gitignore`; caches and build output no longer appear in the ownership
  record, and root files a task declares are listed under `declared`.
- **Tasks and their paths are fixed when Decompose closes.** The Writer refuses a new task or changed paths after
  the `decomposed` gate, and the leash opens a task's envelope only as it was in the commit that recorded that gate.
  `allowed_paths` and `forbidden_paths` must be plain product-relative paths: the decomposed gate and the Writer
  refuse `..`, absolute paths, `.`, `//`, backslashes and control characters, and `deltafuse leash --file` resolves
  such a path and refuses one outside the product.
- **A write envelope covers its own Change only.** It names its Change directory (visible in `next --json`), `*` in
  a Change glob is one path segment, and a converged Change's files are closed.
- **A config without `workflow.leash` is `enforce`** for the leash, the hook, `advance` and all three installers;
  the hook read it as `enforce` and `advance` as `off`.
- **A product in a subdirectory of a git repository is refused** by `deltafuse init`, `init.sh`, `init.ps1` and
  `deltafuse leash`, and `validate-layout` reports it: nothing in such a product was ever judged.
- **Nothing runs on a Core the product does not pin.** Gates, `advance`, `state`, `evidence`, `coverage`, `next`,
  `validate-layout`, `new`, the pre-commit hook and `deltafuse leash` (exit 2) refuse when the config and the lock
  disagree or the running Core is not the pinned one; `decide` still works, so the human can close Changes before an
  upgrade.
- **The pre-commit hook runs the interpreter that installed DeltaFuse.** It ran the first `python` on PATH, which
  could be another DeltaFuse. `DELTAFUSE_PYTHON` overrides it; `python` on PATH runs only if that interpreter is
  gone.

### Fixed

- **A task's Red no longer counts a test another task's Red already recorded as failing**; the refusal names that
  task. **A task is set `declared` only on its authentic Red record.**
- **pytest is recognised however it is started**: behind `python -X ... -m pytest`, `python3`, `py`, and `uv`,
  `poetry`, `pipenv`, `pdm`, `hatch` or `rye run`. A command that runs pytest, Maven or Gradle through something the
  Core cannot read (`bash -c "pytest"`, `python -c "...pytest..."`) is refused instead of trusted on its exit code.
  `workflow.test_commands` entries are split like a shell (quoted arguments work), and `./gradlew`, `gradlew.bat`,
  `./mvnw` and `mvnw.cmd` are one program for authorization.
- **JVM test ids use the class and method, not a JUnit 5 `@DisplayName`**, and the class of a test file is read from
  its `package` declaration. **Surefire, Failsafe and Gradle reports are read from every module at any depth**; a
  module two directories deep reported no test.
- **A `core.autocrlf` checkout no longer causes false refusals.** Content hashes (`base_revision`, the frozen
  oracle, the pytest config) ignore line endings, and a Writer-written file git checks out with CRLF (a Windows
  clone, `git stash pop`) is no longer reported as written by hand. The leash reads committed files with
  `git cat-file`, so a long path on Windows no longer reads as deleted.
- **Decisions bound to a Change stop every gate and the queue** while they are proposed or answered without
  `decide`; they were checked at `analyzed` and `specified` only.
- **A task `cancelled` or `superseded` without the human's verdict or the Core's `state` receipt stops the gates and
  the queue**; the status written by hand used to excuse the task. The human can cancel a task in `declaring` or
  `implementing`.
- **A Change status the journal does not back halts `next`** (`converged`, `archived`, or `blocked-on-decision` with
  no proposed Decision), and `advance` finishes an interrupted transition only under its own gate.
- **Reopening a task blocked after the `implemented` gate returns the Change to `declared`**, so it can be declared
  and implemented again; a reopened task is restored to the first declaring snapshot, also after a gap reopen.
- **A claim whose tasks were all superseded on an already-green Red can converge** on those Red records.
- **Every `Outcome:` line of verification.md is read**; a gap anywhere stops `converged`.
- **`deltafuse archive` moves the package in one rename.** It works from inside the Change directory, a directory
  another process holds archives nothing, and the Change's intake sources move to `docs/archive/intake/`. Fuseback's
  reports under `docs/intake/fuseback/` are not pending intake, and the archive never moves them.
- **The CI leash passes honest histories**: a range with a Change's work and its archive, a Change done in one
  commit, or one squashed with its archive. Without a usable base the workflow template judges the head commit
  instead of judging nothing.
- **The pre-commit hook lets the first commit of a repository and the commit that installs DeltaFuse through**, and
  `deltafuse leash` in a repository with no commit says "not judged" and exits 0.
- **The Analyze name-family rule applies only to `family.member` event and key names**; packages and property
  prefixes are not families, so the `analyzed` gate of a JVM product can close.
- **The context budget counts files of any encoding**; a cp1251 source is no longer almost free. **An evidence
  record whose runner output contains U+0085 keeps a valid stamp.**
- **A Red test reading dunders** (`type(x).__name__`, `__module__`, `__qualname__`) is no longer refused as private
  access.
- **The Writer writes each kind only into its own file** (`--kind routing` cannot write `coverage.yaml`); creating
  an identity that already exists is a clean `already_exists` refusal, and `set /title` on a task rewrites its
  heading.
- **`init.ps1` resolves a relative target against PowerShell's current location**, not the process directory. All
  installers write `.gitignore` entries on their own lines and add `.deltafuse/tmp/` and `.deltafuse/journal/`;
  `init.sh` creates the file when missing, and `init.ps1` no longer corrupts the last line or writes a BOM.
- **Docs, skills and messages match the tools**: intake `--input`, the Writer's `decision` kind, `--note` help,
  Maven test roots, the JVM frozen-file rule, a bugfix skipping Specify, the typed Delta as a reading of the Change,
  and the slice statuses the Core has (`draft` and `specified`). The refusal of a Green over a changed frozen oracle
  says to block the task and stop instead of recording Red again.

### Added

- **Warnings when commits go unjudged.** `deltafuse leash`, `validate-layout` and `deltafuse next` warn when the
  leash is on and no pre-commit hook runs it in this clone (a fresh clone, a changed `core.hooksPath`): `warnings`
  in the `next --json` snapshot (always present) and on stderr, silent when CI is set. `deltafuse leash` prints its
  warnings in text and `--json` mode and says why a diff was not judged (the first commit, DeltaFuse not installed
  at the base). Text-mode `next` prints warnings, and `next` names `deltafuse archive` for a converged Change not
  yet archived.

## [3.3.13] - 2026-11-16

An audit of 3.3.12 in five areas (lifecycle, leash and Writer, evidence, and Fuseback's JVM harness and pipeline)
found that the proof the gates rely on was weaker than the documents promised. This release fixes what a Worker
reaches by mistake or while trying to get to green. What it still cannot stop - deliberate forgery by a Worker that
shares the human's shell - is listed in [core-and-worker.md](docs/core-and-worker.md#what-the-core-does-not-stop).

### Changed

- **Regression and verification must run the whole suite and pass it.** A run with any failed or not-run test is
  refused whatever its exit code (Maven `-fn`, pytest exitstatus hooks), and so is a run over part of the suite: one
  file, `-k`, `-Dtest=`, `-pl`, or anything added to the declared `workflow.test_commands`. A product that declares
  `mvn -B test` runs exactly that for regression; `mvn -B test -Dtest=...` is refused.
- **Red is judged on the task's own tests.** A failing test elsewhere in the suite made an authentic Red while the
  task's own test already passed. Red now looks only at the test files Declare wrote or, for a committed test, the
  file or class the command names (`pytest tests/test_x.py`, `mvn test -Dtest=CalcTest`); a failure of another test
  is refused as `not-the-tasks-tests`, a Red that names no test as `tests-not-named`.
- **A Change closes without converging only by the human's recorded verdict.** `rejected`, `duplicate`,
  `superseded` and `not-reproduced` had no writer: a status written by hand archived with no check, vanished from
  `next` and lifted the `init --force` guard. `deltafuse decide <change-dir> --close --status <status> --note "<why>"`
  now writes them, with the rationale, the other `CHG-NNN` for duplicate/superseded and the not-reproduced proof,
  and records receipts. A hand-set terminal status halts `next` and does not archive. An `analyzed` Change (for
  example after the human rejected its specification) can now be closed `rejected`, `duplicate` or `superseded`.
  The run and verify skills tell the Worker to stop and report; the human closes.
- **A commit cannot relax the leash it is judged by.** The verdict uses the base's `workflow.leash` and
  `workflow.code_roots`; a commit that relaxes the leash or changes the code roots is refused, so the human commits
  that change on its own. Within a step `advance` keeps the mode the step started with.
- **A task's context budget is the product's.** The decomposed gate checks the `context` budget in
  `.deltafuse/config.yaml`, not the task's own field; `artifact write` refuses a `context_budget` from the Worker,
  and a glob in `allowed_paths` counts the files it covers.

### Fixed

- **A feature Change can no longer skip the specification Human Gate.** `advance --gate decomposed` from `analyzed`
  is the bugfix path with the spec unchanged, but it was open to every Change: a feature whose spec-delta.md was
  still `proposed` converged and archived without a human seeing the specification. From `analyzed` the gate now
  refuses any intent but `bugfix`, and a bugfix whose spec-delta.md changes anything; `converged` and `archive` need
  spec-delta.md accepted with a `decide --spec` receipt that still matches its bytes.
- **Decompose gets its turn after a `tasks-missing` reopen.** Accepting the specification again walked `decomposed`
  and `declaring` on the old tasks, so a slice left for Decompose could never get a task that could be declared.
  When a slice has no task the Change now stays `specified` and `next` sends Decompose naming those slices.
- **A Red over a committed test freezes that test.** Nothing was frozen when Declare wrote no test file, so
  Implement could weaken the test and pass Green.
- **A Red that fails on its environment is refused** (`environment-error`): a missing data file under a test
  directory, or a package neither installed nor written by the task. **An all-skipped or xfail Red is no longer
  already-green**; it is `blocked`.
- **Gates re-check the runner.** A record `deltafuse evidence` refused (`python -c`, an unauthorized runner) still
  satisfied the gates, and a bare `python <file>.py` with no report stood in for pytest or Maven. Gates now re-check
  authorization, and a report-less interpreter is refused on a product whose tests run under pytest, Maven or Gradle.
- **coverage.yaml is derived from the tasks every time.** Claim status stayed `pending`, every claim of a slice was
  covered by the first task's evidence, and a hand edit could cover a claim with no task. Claim status now follows
  the claim's tasks, a cancelled task stops covering, a later task is listed, and `converged` refuses a claim with
  no task of its own or linked to records that are not its tasks'.
- **The isolated oracle run no longer brings plugins back** through `-o addopts=...` or an unfrozen `-c` file.
- **Maven multi-module test ids carry the module**, so a same-named passing test in another module no longer
  overwrites a failing Red test. **A JVM `@BeforeAll` failure is a test that never ran**, not a Red no Green
  could pass.
- **`--timeout` stops the whole test run**: on Windows the tree of `mvn.cmd`, cmd.exe and java is killed, so a
  hanging test no longer hangs `deltafuse evidence`. **Evidence summaries decode the runner's own encoding**
  (cp1251), and **verification records the changed paths the Core computes**, so an honest verification on a dirty
  tree is authentic and a refused one no longer satisfies `converged`.
- **The pre-commit hook judges what the commit records.** It diffed the working tree, so a write that was staged
  and then reverted in the working tree committed unseen; it now judges the staged tree and its bytes.
- **`advance` judges the whole step, its commits included**, from the commit the step started from, so one
  `git commit --no-verify` no longer launders a write outside the envelope. Merges are left to CI.
- **Non-ASCII paths and renames are seen** (`-z`, `core.quotePath=false`, no rename detection). **Dropping the lock
  from the index** (`git rm --cached`) no longer turns the hook off.
- **Junk evidence opens no envelope**: only a record `deltafuse evidence` stamped for that Change, task and phase
  opens a task's Declare/Implement envelope, also while a human decides. **A human decision's archive vouches only
  for its own record.** **A declared task keeps its paths**: the Writer refuses `allowed_paths`/`forbidden_paths`
  once a task leaves `pending`, and the envelope reads them from the task as declared at the base.
- **The Writer works on autocrlf checkouts and stays in its Change.** Updates on a CRLF checkout were refused with
  `format_change_required`; a target such as `../../../src/evil.yaml` was written outside the Change; a nested
  Core-owned field such as `analysis/routing` was writable. All three are fixed.
- **CI judges a pull request from its merge base** (`B...H`), and **the hook is installed where `core.hooksPath`
  points** (a shared hooks directory outside the repository gets a message instead).
- **init.sh and init.ps1 pin the same identity as the Python installer** on `\r\r\n`, upper-case non-ASCII names
  and Hidden files.
- **A Decision's Human Gate receipt is bound to the bytes the human answered.** An accepted DEC rewritten later
  still read as accepted, and a second file reusing an accepted id counted as answered.
- **The transition chain refuses a gate out of turn** (a single `normalized -> converged` receipt replayed as valid).
- **`decide` with stdin from NUL refuses instead of hanging** on Windows, and **`deltafuse state` keeps Cyrillic
  readable** in the frontmatter it rewrites.
- **Docs say what a Human Gate proves**: that a verdict came from `decide` and still matches its bytes, not who ran
  it.

## [3.3.12] - 2026-11-12

### Fixed

- **The framework identity a product lock pins no longer depends on line endings.** Both digests
  hashed raw bytes: the bundle manifest's (`get_executing_framework_identity`,
  `get_installed_lock_hash`, `deltafuse init` from a wheel) and the checkout's content hash
  (`compute_framework_content_hash`, `init.ps1`, `init.sh`). On Windows `sync_assets.py` wrote
  `manifest.json` CRLF (`write_text`) while git, with `eol=lf`, still showed it clean; products
  pinned that digest, a checkout to another branch and back rewrote the file LF, and the Artifact
  Writer refused every write in every product pinned to that version ("does not match running
  framework asset identity", 2026-10-27). Now a text file (no NUL byte) is hashed with CRLF read
  as LF - the rule `sync_assets.py` already copied assets by - and binary files stay byte-exact;
  `sync_assets.py` writes the manifest as LF bytes. A test hashes the same content CRLF and LF.
  Older locks get no transition: a product moves to 3.3.12 with `deltafuse init --force`, like any
  version change, once its active Changes are archived.
- **The pre-commit hook lets a branch without DeltaFuse commit.** The hook lives in the git dir, so it ran on
  every branch of the repository: on one cut from the mainline before DeltaFuse was installed it refused
  every commit ("Not a DeltaFuse product"). It now exits 0 when `.deltafuse/lock.yaml` is neither on disk
  nor at HEAD; removing the pin on a DeltaFuse branch still runs the leash. Re-run `deltafuse init --force`
  to get the new hook.
- **Coverage follows a claim routed to another slice.** `coverage.yaml` kept a claim's previous slice whenever
  that slice still existed, with its spec_refs, tasks and evidence: after a `tasks-missing` gap pass routed
  three claims to the slices whose tasks test them, they stayed on a slice with no task and `converged` would
  refuse again. The slice now comes from the slices' claim lists, the one routing sends the claim to first
  when two list it; a claim whose slice changed starts its record afresh.
- **The leash takes the gap pass's writes after a reopen.** The chain of steps since the commit base ran
  from Verify back to Analyze, and a chain going backwards added no envelope: the routing and coverage of
  the gap pass were refused once the `analyzed` gate had moved the Change to Specify. A `decide --gap`
  since the base now restarts the chain at Analyze.
- **The leash takes the records `decide --gap` archived as the human's under `core.autocrlf`.** It matched a
  deleted Green or regression record by the digest of its bytes at the base, git's LF blob, against the
  archive's working-tree bytes, CRLF on such a checkout; every moved record read as a Worker's deletion and
  the pre-commit hook refused the human's reopen. Both sides are now compared with LF line endings.
- **The `intake` gate needs a claim.** It checked only that `request.md` exists, so it closed on the scaffold
  `deltafuse new` writes: a Worker advanced while its write of the request failed, and the transition receipt
  was stamped on a request with no claims. The gate now refuses a `request.md` with no `CR-NNN` (or `O1`/`E1`)
  claim.
- **`tasks-missing` has a route back.** `deltafuse decide <change-dir> --gap tasks-missing --status reopened`
  sends the Change to Analyze as `spec-gap` does, and the `gap` pass routes the claims no task carried to the
  slice whose task tests them, or leaves them for Decompose to give their slice a task. Before, Verify recorded
  the gap honestly and `next` halted with no way out: on an owner's service three claims were routed to a
  slice that got no task, though the other slices' tasks implemented and tested them.
- **The task context budget counts the requirements a task cites, not the whole spec module.** A `spec_ref`
  with an anchor counts the module's preamble and that requirement's section; the implement skill reads exact
  spec references. A module Fuseback writes holds every characterized requirement of a capability (on an
  owner's service, 222 requirements and ~72k tokens), so any task citing one of them failed `decomposed`
  against the 64000-token default however it was split. A `spec_ref` without an anchor, an anchor with no
  heading in the module, or a module the task also writes still counts the whole file.

## [3.3.11] - 2026-10-26

No framework changes. Released as the pair of Fuseback 3.3.11, whose changes are Spring services on the JVM:
characterizing a Java service and writing its spec with a ~30B open model, measured against Opus 5.5 on an owner's
service (see Fuseback's changelog).

## [3.3.10] - 2026-10-23

### Added

- **`workflow.evidence_timeout`**: how many seconds `deltafuse evidence` lets the test command
  run, for the product (default 90; `--timeout` still overrides it for one call). A Maven or
  Gradle build compiles the module before one test runs, and on a service of a few hundred
  classes that alone outlasts 90 seconds; no skill tells the Worker to pass `--timeout`.
- **`deltafuse validate-config` checks the capability catalog against its schema** when there is
  one (`docs/spec/_capabilities.yaml`), as the `specified` gate does. `fuseback handoff` checked
  it with `deltafuse artifact validate --kind capability`, which 3.3.9 removed.

### Changed

- **The Artifact Writer's contract names only `create` and `update`.** The request-envelope schema
  (`docs/contracts/artifact-writer.schema.yaml`) and every descriptor's `allowed_operations` still
  listed `validate` and `describe`, whose commands 3.3.9 removed; nothing read those values. The
  descriptor index (`process/artifact-operations/manifest.json`) now carries each descriptor's own
  list - it had kept the old one, and for `decision` had never named `create` and `update`.
- **The README names both ways to validate an installed product**: `deltafuse validate-layout`, and
  without Python `tests/validate-layout.ps1|sh` - the shell installers' pair, kept for them.
- docs/state-machine (en, ru): a task can be marked `blocked` from `pending` once its Red is
  recorded; the transition table keeps it so the Core's refusal names what is missing.
- **A Green is judged the same way in all three places that judge it** - `deltafuse evidence`
  when it records the Green, the `implemented` gate, and the coverage summary Verify reads. Each
  had kept its own selection of checks, so `deltafuse evidence` recorded as authentic a Green with
  no Red or over an already-green Red, and the gate refused it a step later. Recording now refuses
  it at once, with the gate's own message. The record-time coverage refusal now reads "did not
  pass the tests Red recorded as failing", as the gate's does.
- **A process loads the schemas once.** Every `SchemaRegistry` parsed and meta-validated all
  schema files again (~0.3 s); one command built several (the module default, one per evidence
  write, one per decision). The loaded schemas are now shared per directory and file signature,
  so an edited schema is still read anew.
- **`deltafuse` starts faster** (in a clean environment ~0.6 → ~0.4 s per call): the schemas are
  no longer loaded at import (`schemas.default_registry` is gone; a command loads them when it
  validates), and `importlib.metadata` is imported only by an installed wheel, which has no
  `VERSION` file to read.

- **The test suite runs in parallel**: `pytest-xdist` joins the `dev` extras, CI runs
  `pytest -n auto`, and the docs say so (about 2 minutes instead of 7-8 on 16 cores).

- **`deltafuse init` checks the layout it installed.** The check of an installed product (lock,
  config, adapter skills against the lock) ran only when someone called `validate-layout`; `init`
  now runs it on the product it just installed or upgraded and exits 1, naming each problem, when
  the layout is invalid. `validate-layout` stays for the later check: `fuseback handoff` runs it
  on the product it hands over. The bench installs through the Python API and is unaffected.

### Fixed

- **The leash hook is installed in a submodule.** A product whose `.git` is a file (a service
  that is a submodule of an aggregator repository, a linked worktree) got no pre-commit hook,
  silently: the hook directory is now asked of git (`git rev-parse --git-path hooks`).
- **`init.sh` computed a framework hash the Core never accepts.** Since DF3-003 it recorded
  `pyproject.toml` as `pyproject.toml:<hash>`, where `hasher.py` and `init.ps1` write
  `pyproject:<hash>`, so a product installed with `init.sh` from a checkout pinned a lock hash the
  Core's check refuses. A test now computes the hash with all three on one tree.
- **A checkout's framework hash no longer moves when pip writes `src/*.egg-info`** (every editable
  install and wheel build): the hash skips it, as it skips `__pycache__`, in `hasher.py`,
  `init.ps1` and `init.sh`. Found as a race once the suite ran in parallel - the wheel smoke
  rewrote it while other tests compared a product's lock against the checkout.

### Removed

- **`deltafuse validate` and `deltafuse lint-context`** (owner decision 2026-10-23). No skill and
  no bench code called them, and every gate already runs the same checks: `validate` was the
  package validation `check-gate` and `advance` run first, and `lint-context` the slice and task
  context-budget checks inside it. The token counting mode still reaches the journal through
  `check-gate`. The budget functions lose the `receipt` parameter only
  `lint-context` passed.
- **`deltafuse bench journal`.** deltafuse-bench reads the journal through the Python API
  (`deltafuse.bench.journal.collect_attempts`); nothing called the command.
- `scripts/evaluate_artifact_writer.py`, its tests and its corpus: the paired small-model
  protocol of AW-35/AW-20, superseded by the bench qualification and called by nothing. Its five
  tests of JSON Pointer escaping in `apply_artifact_patch` (AW-46) moved to `test_artifact_patch.py`.
- Internal: `evidence._is_authentic` (its checks were already in the record's error list) and
  helpers only tests used (`is_change_id_archived`, `estimate_tokens`, `estimate_files_tokens`,
  `last_receipt`, `validate_or_raise`, `validate_step_contracts`, `cleanup_orphaned_staging`).

## [3.3.9] - 2026-10-22

### Added

- **Gate retries count `advance`.** The command journal read gate attempts from `check-gate`
  alone, and since the skills close every gate with `advance` (one call, check and stamp), the
  bench's T3 gate-retry threshold read 0 for every Worker that followed them - a refused `advance`
  was never a retry. `advance` now counts as a gate attempt like `check-gate`, a refused one is
  journaled with one error per gate finding (so a refusal that only waits for the human is still
  told apart), and `TransitionError` carries those findings. T3 measures again: runs before 3.3.9
  are not comparable on it. Owner decision 2026-10-22.

- **The `analyzed` gate routes a claim that adds to another capability's list to that capability.**
  Bench case M04 (2026-10-04..21): every failed run made security.ratelimit the primary of the
  claim asking for a new audit event, `ratelimit.penalty_started`, and listed monitoring.audit as
  related only; a related capability gets no slice, so the event never reached the audit catalogue
  in the spec or the code, and Verify said `converged`. The analyze skill even said to list such a
  capability as related. Now a claim naming a new `family.member` in backticks - absent from every
  live spec, while another capability's spec lists members of that family - must route to that
  capability as primary; the gate names the claim, the name and the spec line, and the skill says a
  claim that changes what another capability owns routes there. Over the 126 bench runs on disk the
  rule flags the 9 M04 runs routed that way and no other run of M01-M04.

### Fixed

- **The leash takes what the human's `decide` wrote as the human's, before anyone commits it.**
  Fuse-Back, Maven J01 (2026-10-21): after `decide --gap spec-gap --status reopened` the enforce
  leash refused `advance --gate analyzed` - the `gap-reopen` receipt 3.3.8 appends to
  `transitions.jsonl` was missing from the receipt kinds the leash knows ("not a Core transition
  receipt"), and the Green/regression records `decide` archived and the spec-delta.md it set back to
  `proposed` read as the Worker's writes outside the envelope. Committing made the advance pass;
  the bench commits after every human decision and never saw it. Now a file whose bytes a `decide`
  receipt vouches for, a deleted record whose bytes lie in a receipted reopen archive, and a product
  file a task reopen restored to its `declaring` snapshot pass; a reopened task had the same gap.
  Other bytes are judged as before. `decide` says to commit after a reopen. docs/contracts/leash
  (en, ru) updated.
- **The `declaring` snapshot names a copy by its content, so a deep path stays short.** Fuse-Back,
  Gradle J01 (2026-10-21): 3.3.8 mirrored each task's product files under
  `.deltafuse/snapshots/<change>/<path>`, ~45 characters on top of a 104-character test path, and
  `git add` on Windows failed with "Filename too long" (the gate itself passed). A copy is now
  `.deltafuse/snapshots/<sha256>` - 85 characters from the product root whatever the source path,
  one copy per content - and the receipt's `{path: sha256}` is how reopening finds it. Copies 3.3.8
  took in the mirrored layout are still restored. README (en, ru) says a product with deep paths
  needs `git config core.longpaths true` on Windows; DeltaFuse does not change git configuration.

### Removed

- **`deltafuse bench init` and the bench's case loader moved to deltafuse-bench** (`deltafuse-bench
  init <case> <dir>`, same output). `deltafuse.bench.init_product` and `deltafuse.bench.loader` were
  used by the bench alone - the framework's tests never ran them. The framework keeps what a
  product produces: its command journal (`deltafuse.bench.journal`, `deltafuse bench journal`).
- **The legacy `artifact describe|create|update|validate|update-index` subcommands** (owner
  decision, codebase audit 2026-10-21). No skill and no bench run used them: `artifact write` is
  the Worker's path, creates or updates, and keeps the `change.yaml` index itself. With them went
  `export_tool_schemas`, `ArtifactService.validate`/`describe` and the request-envelope helpers of
  `ArtifactRegistry` (`get_envelope_schema*`, `validate_operation_envelope`,
  `validate_operation_input`), about 900 lines; their CLI tests' properties (stdin input, a
  Core-owned field refused with exit 3, a duplicate JSON key refused before anything is written)
  are now tested on `artifact write`. docs/using (en, ru) updated. The request-envelope contract
  `docs/contracts/artifact-writer.schema.yaml` stays for now; nothing reads it at run time.

### Changed

- **`paths` in `.deltafuse/config.yaml` are fixed, and `validate-config` refuses another value**
  (owner decision on the codebase audit). The Core names `docs/changes` itself about a hundred times
  and the other document directories likewise; only the queue, the board and `artifact write`
  followed `paths.changes`, so a product that moved it was half-read. `paths.intake`, `changes`,
  `specification`, `decisions` and `archive` must keep their defaults; an unknown `paths` key is
  refused too. The skills no longer tell the Worker to resolve artifact roots from the config.
- **The Core recovers an interrupted Writer transaction.** `recover_pending_transactions` had no
  caller, though docs/using said the Core ran it. Every Writer operation now runs it first, under
  the mutation lock: a write cut after its file was published gets its receipt, one cut before is
  cancelled, anything else is marked `ambiguous_stopped`. docs/using (en, ru) now say what it does
  (it never restored a file: a `prepared` transaction had not replaced one).
- **`artifact write` exits 3 for a stage refusal** (`unauthorized_stage`, `stage_halted`), as the
  retired `artifact create` did: 3 is a policy refusal, 2 a malformed request. It exited 2.
- **The Core is a tenth smaller (src 19.4K -> 17.6K lines), with no check weakened.** The codebase
  audit (backlog/roadmap/codebase-audit/AUDIT.md) found the growth was the same file-reading and
  refusal code copied into each fix. Shared helpers now read YAML records, frontmatter directories,
  JSONL journals and config sections, write files atomically, build halts and CLI failures, and run
  git; dead definitions, unused imports and parameters are gone. Each change kept every refusal and
  receipt: what `deltafuse next` prints is pinned word for word by a new golden test
  (tests/golden/next_texts.json), the CLI was compared on 120 argv cases, and the gate checks on 452
  calls, before and after. One effect is visible: a broken route is reported once per gate, not
  twice.
- **The skills are a tenth shorter (41.3 KB -> 37.1 KB), with no rule dropped.** A Worker reads one
  skill on every step. Removed are sentences that repeat another sentence of the same skill, or a
  Core refusal that names the fix at the moment it matters (implement: the frozen-oracle and
  `blocked` refusals; declare: the sibling-oracle refusal; verify: the coverage mapping), stale
  lines (declare named `check-gate --gate converged`; verify ended with a line about Specify;
  analyze kept notes from before the Artifact Writer), and "why" narration. Every skill now says
  the Core owns `advance` and stops when `advance` fails, not `check-gate`.
- **`deltafuse next` names `advance --gate <gate>`, never `check-gate`.** Every step skill closes a
  gate with `advance` alone (one decision, one call), and the reasons and envelopes `next` wrote
  said `check-gate`. For a Declare or Implement task the envelope now says to advance once `next`
  names no other task, as the skills say.

### Fixed

- **A task reopen counts only in its own Change.** The leash looked the reopen up by task id alone,
  so reopening TASK-001 of one Change let a Red record or a reopen archive of TASK-001 in any other
  Change through.
- **`check-gate` refuses an unknown gate**, as `advance` does; a typo printed "passed" and exited 0.
- **`validate-config --json` exits 1 on errors and prints only the JSON.** It printed the JSON, then
  the "valid" line, and exited 0 whatever the errors.
- **The coverage summary names what the `implemented` gate refuses**: a Green with no Red, and on
  the code route a Green over an already-green Red.
- **A dead legacy-vocabulary text search is gone.** Its pattern held backspace bytes where `\b` was
  meant and matched nothing; the v2 statuses it meant to catch are refused by the schemas' status
  enums, and fixed it would have refused prose that says "targeting".
- **The analyze gap pass closes the `analyzed` gate.** After `decide --gap spec-gap`, the skill's
  step 3 closed the gate only for the `coverage` pass, so a literal Worker could finish the gap pass
  and never advance. It now reads "`coverage` or `gap`".
- **The record-time `changed_paths` check names a forbidden path and docs/ops product code.**
  `deltafuse evidence` kept only gate messages holding "<record>.yaml:", and those two messages have
  no colon after the record's name: the record read authentic and the gate refused it a step later.
- **Green's isolated run reads `pytest.cmd` as pytest.** The oracle stripped only `.exe` from the
  runner's name and raised `ValueError` on a Windows batch shim.
- **The already-green advice finds `TASK-NNN-<slug>.md`.** It read `tasks/<id>.md` only, lost
  `requirement_delta`, and sent a task that could close as superseded to the human.

## [3.3.8] - 2026-10-21

### Fixed

- **The Worker blocks a task only after a Green attempt.** In the reference run ref-v338-a
  (qwen3.8-27b, M01, 2026-10-20) the Worker, reading the history of a reopened task, ran `deltafuse
  state --status blocked` "as a probe" before writing any code; the Core accepted it and the run
  halted for the human over an oracle nobody had tried. `deltafuse state --task <id> --status blocked`
  from the Worker is now refused until the task has a Green the Core recorded (stamped, no earlier
  than the task's Red), and a task with no Red cannot be blocked at all; the refusal names the Green
  step. The implement skill no longer says "do not record Green" for a wrong oracle: it says to record
  Green against it as declared, and docs/workflow (en, ru) says the same. The human's decisions are
  unchanged.

- **A run that ran no test is not evidence.** Fuse-Back, Gradle J01 (2026-10-09): right after Green,
  regression ran the same `gradle --no-daemon test`, Gradle reported the test task `UP-TO-DATE` and ran
  nothing, and the record read `exit_code: 0`, `passed`, authentic; the `implemented` gate closed, and
  only `converged` noticed, for the verification run. For a runner whose report the Core reads
  (pytest, Maven, Gradle), `deltafuse evidence` and every gate now refuse a passing Green, regression
  or verification run with no report written by that run, or with one naming no test that passed or
  failed. When Gradle's log shows the task was skipped (`UP-TO-DATE`, `FROM-CACHE`) the refusal says so
  and names `--rerun`; the implement and verify skills and docs/workflow (en, ru) say the same. The
  Core does not rewrite the Worker's command. A pytest run that names its own `--junitxml` is read from
  that file. Runners without a report the Core reads are not judged this way, and a multi-module Gradle
  build that skips some modules still leaves a fresh, partial report - only `--rerun` covers that.

- **Red may not change a test another task's Red froze.** In the reference run ref-m02-366-1
  (qwen3.8-27b, M02, 2026-10-11) TASK-003, reopened and declared again, rewrote
  `test_interleaved_admits_never_block`, which TASK-002's Red had already frozen. Two Reds then froze
  two bodies of one test, no file could satisfy both, and the Worker - rightly - stopped in Implement
  again and again until the run was stopped. `deltafuse evidence --phase red` now refuses, before
  running anything, while any other live task's frozen oracle no longer matches the tree, naming the
  task and the test; the declare skill and docs/workflow (en, ru) say to write a new test instead.

- **A required token count waits for a silent tokenizer.** With `DELTAFUSE_TOKENIZER_REQUIRED` set,
  `count_tokens` retried nothing: in ref-m02-366 a `check-gate` the Worker ran in the sandbox failed
  on a few seconds of the machine's loopback silence. It now asks again after 1, 2, 4, 8, 15 and 30 s
  before refusing; without the variable it falls back to the heuristic at once, as before.

- **A Verify `spec-gap` has a way back: the human reopens the Change for Analyze.** In the
  reference run ref-m04-365-2 (qwen3.8-27b, M04, 2026-10-11), and in Fuse-Back on J03 (2026-10-09),
  Verify recorded `spec-gap` honestly - Specify had left out a catalogue row, in a spec file no slice
  named - the `converged` gate refused it, and no command led back: the queue chose Verify seven times
  and the run was stopped as stalled. Now `deltafuse next` halts for the human on a recorded gap, and
  `deltafuse decide <change-dir> --gap spec-gap --status reopened [--note]` archives verification.md,
  the verification run and the tasks' Green and regression under `reopened/verify.<n>/`, returns the
  slices to `draft`, the tasks to `declared` and spec-delta.md to `proposed` (each rewrite vouched by a
  gate receipt), and rewinds the Change to `analyzing` with a `gap-reopen` receipt the transition chain
  replays. Analyze gets a `gap` pass that may widen the slices' bounds; once the human accepts the
  specification again, the Core walks `decomposed` and `declaring`, and Implement re-records Green and
  regression on the code already there. Other gaps still halt, now saying there is no route back. The
  leash takes the verify archive as the human's write. Docs (workflow, state-machine) and the verify
  and analyze skills describe it.

- **Reopening a task puts its product files back as the `declaring` gate found them.** In the
  reference run ref-m04-363-2 (qwen3.8-27b, M04, 2026-10-11) the Worker wrote TASK-002 to the
  accepted spec in Implement, proved four of its own frozen tests contradictory and blocked the
  task, leaving the code in place. Reopening archived the Red but not the code, so the corrected
  oracle passed on it: Red `already-green` for a task promising a delta, a second halt on the same
  task, and the run ended - the Worker had done right. The `declaring` gate (every Red taken, no
  task implemented) now copies each live task's product files (its listed `allowed_paths` outside
  Declare's test globs, stubs included) to `.deltafuse/snapshots/<change>/` and records their
  digests in its transition receipt (`product_snapshot`); `decide --status reopened` restores the
  task's files to those copies, refuses when a copy no longer matches its digest, and names the
  restored files in `reopen.yaml` and the next declare step. A sibling that changed the same file
  loses that change too; its evidence goes stale and the queue sends it back to Implement (owner
  decision 2026-10-11). docs/workflow and docs/state-machine (en, ru) and the declare skill say so.

- **`workflow.code_roots` sets where a `code`-route Change reads and writes (target 3.3.8).**
  Fuse-Back on J03 (2026-10-08): in a multi-module Maven repository the code and tests live in
  `<module>/src/main/java` and `<module>/src/test/java`, and every phase contract named only the
  root `src/**` and `tests/**`, so no Change there passed `decomposed` ("outside the phase
  contract", "outside what this Change may write", "may change no product file"). The key
  `workflow.code_roots` was accepted by validate-config and read by nothing; **it now takes
  effect.** `context.code_write_globs(product_root)` returns it, or `src/**`/`tests/**` when it is
  unset, and those two globs are replaced by it in the Declare, Implement and Verify contracts
  (`allowed_read` too, so the Worker sees the module's code), in `deltafuse next`'s envelope and
  the human guide, in task `allowed_paths` at `decomposed`, in the bound of a slice with no target
  paths (`leash.capability_roots`, no longer dead), in the reachable-Green check and in the leash's
  orphan-product rule. A module keeps code and tests under one glob (`svc/src/**`); with the key
  set, Declare's Red `changed_paths` are bounded by the roots rather than by `tests/**`. Without
  the key nothing changes. docs/context-model and docs/contracts/leash (en, ru) describe it.

- **`deltafuse evidence` runs `mvn`, `gradle` and `gradlew` on Windows.** Fuse-Back on J01
  (2026-10-08, Windows 11, Maven 3.9.12): `-- mvn -B test` ran nothing - Maven on Windows is
  `mvn.cmd`, which CreateProcess does not find by the bare name - and Red was recorded
  `fixture-error` with `[WinError 2]`, although `mvn -B test` is the runner `workflow.test_commands`
  and the skills name; writing `mvn.cmd` in the product breaks Linux and CI. On Windows the Core
  now resolves the runner through `shutil.which` (PATHEXT) and, when it is a `.cmd`/`.bat`
  script, runs that script - for the evidence run and for Green's isolated run of the frozen
  tests - while the record keeps the command as the Worker gave it. A runner with a path
  (`./gradlew`) is looked for in the product. Only batch scripts are substituted: a PATH lookup
  of `python` would find another interpreter than the venv's own, which CreateProcess prefers.
  cmd.exe reads `& | < > ^ %` in a batch file's arguments as its own, so such an argument is
  refused before anything runs. A runner found nowhere is recorded as "runner `mvn` not found
  on PATH" (exit 127) instead of the bare `[WinError 2]`. Elsewhere than Windows nothing changes.

- **Red no longer takes Specify's uncommitted output for its own change.** Fuse-Back, shopkit
  (2026-10-08): Specify changed `docs/spec/shared/general_utilities.md` and nobody committed
  between steps; Red's Core-computed `changed_paths` (the git dirty set) took the spec file along
  with the test, `deltafuse evidence` said "authentic", and the `declaring` gate refused the record
  a step later, when only the human could undo it. The bench never saw it: its runner commits
  after every step. The `specified` gate now records, in its transition receipt (`spec_snapshot`),
  the digest of every uncommitted `docs/spec/**` file it accepts; evidence leaves such a file out
  of Red's, Green's and regression's `changed_paths` while its bytes still match
  (`core/spec_baseline.py`). A file changed after acceptance still counts. And `deltafuse
  evidence` now runs the gate's own `changed_paths` check on the record it writes, so a path
  outside the phase contract is named at once (for a spec file: "changed after the `specified`
  gate accepted it"), not at the gate. docs/workflow (en, ru) describe it.

- **Decompose says what `requirement_delta` means for a task that guards existing behavior.** In
  the reference runs on M03 (qwen3.8-27b, 2026-10-08) the backward-compatibility claim (CR-009, a
  `constraint`) became a guard task whose test passes on unchanged code. In ref-m03-351 the reference
  labeled it `none`, the Core closed it as `superseded` and the run passed; in ref-m03-356 it labeled
  the same task `added`, and the already-green Red of a task promising a delta halted the run for the
  human (owner rule 2026-10-04). The decompose skill now says the field names a change in behavior: a
  task that only guards behavior the product already has is `none`, even when the Change writes that
  requirement down for the first time. No Core rule changed.

- **The human can reopen a blocked task for Declare.** In the reference run ref-m01-352
  (qwen3.8-27b, M01, 2026-10-08) the Worker declared a Red test no code could pass (a 10 s penalty
  still asserted at t=100), found it in Implement and marked the task blocked, as the skill says.
  The human's only answer was `--status cancelled`, which dropped the task's whole promise - the
  Change then closed with nothing implemented. `deltafuse decide <change-dir> --task <id> --status
  reopened [--note "<why>"]` now moves the task's Red/Green/regression records to
  `reopened/<task>.<n>/` (outside `evidence/`, with the note in `reopen.yaml`), returns it to
  `pending` and journals a `task` gate receipt `reopened`. That task alone may then be declared
  again while its Change is `declared` or `implementing`; a new Red freezes the corrected oracle,
  and Red is still refused once it is declared. Leaving `blocked` is the human's in both ways:
  `deltafuse state` refuses it and names both commands, as does the `blocked` halt. The declare
  skill says how to take a reopened task; docs/workflow and docs/state-machine (en, ru) describe it.
  The leash takes the archive (for a task the journal says was reopened) as the human's write,
  and the reopened task's new Red record as the Core's, so the `implemented` gate names neither.

- **`coverage.yaml` carries the Core's evidence summary per task, and Verify reads it.** In the
  reference run ref-m03-347 (qwen3.8-27b, M03, 2026-10-07) the verify skill already said the Core
  had checked the evidence, and the reference still opened every Red/Green/regression record and
  task file to see for itself: 25 files in one call, against the bench's bounded-reads threshold
  of 24, growing with the number of tasks. The Core now writes `task_evidence` into
  `coverage.yaml` - per task its status, Red result, Green result, whether regression is on the
  current tree, and `problems` from the same checks the `implemented` gate makes - and refreshes
  it at the `implemented` gate as well as `analyzed` and `converged`. The verify skill takes the
  evidence from there and opens a record only when its `problems` or a gate error names it;
  `coverage.schema.yaml` and `docs/workflow(.ru).md` describe the field. No check moved.

- **`deltafuse next` names no ready step when no intake is waiting.** After the archive in the
  reference run ref-m03-347 (qwen3.8-27b, M03, 2026-10-07), `next --json` returned a ready
  `intake` step (`intake_pending: false`) next to a `done` halt. The verify skill says to execute
  the ready step `next` names, and the reference opened CHG-002 from the request CHG-001 had just
  delivered. With no intake file waiting and no step asked for, `selected` is now `null` and the
  `done` halt says not to start a Change the human has not stated; `next --step intake` still
  names it, and the exit code is unchanged.

- **A superseded task has no Green, and a stray one does not block the `implemented` gate.** In
  the reference run ref-m03-346 (qwen3.8-27b, M03, 2026-10-07) a task correctly superseded on
  an already-green Red later got a Green record anyway; `deltafuse evidence` accepted it, and the
  `implemented` gate then refused it as "answers an already-green Red" with every task done - no
  step could clear it, and the run stalled. The gate now skips the Green of superseded and
  cancelled tasks, and `deltafuse evidence --phase green` refuses for such a task, saying its
  test stays as regression.

- **A delta task must be able to turn its own Red green.** In the reference run ref-m03-345
  (qwen3.8-27b, M03, 2026-10-07) Decompose split "write the tests" (TASK-001: `allowed_paths`
  tests only, `src/**` forbidden) from "implement" (TASK-002, depending on TASK-001). TASK-001
  ran first and its Red could never pass inside its own envelope; the reference proved it and
  halted. An older run (c336b-m01) closed the same split only by writing `src/` outside the
  task's `allowed_paths`. The `decomposed` gate now refuses, on the `code` route, a task with a
  requirement delta that may change no product file and depends on no task that may; the
  decompose skill says so. Over the 107 Changes of the bench runs to date it flags 5, each such
  a split or a delta task with no paths at all.

- **Blocked is judged on the oracle as declared.** In the Gemma 31B shakedown cls-g31-m03
  (M03, 2026-10-06) the Worker rewrote a frozen test, Green was refused for it, and the task was
  then marked `blocked` as an "oracle mismatch" - a halt that read to the human as a declared
  oracle no code can pass. `deltafuse state --status blocked` is now refused while the task's
  frozen oracle is changed, naming the change; the implement skill says so.

- **Verify reads the Core's trace instead of every evidence record.** In the reference run
  ref-m02-341 (qwen3.8-27b, M02, 2026-10-05) the verify step held 30 files in one call - 15 of
  them Red/Green/regression records, 5 task files - because the verify skill asked the Worker
  to "confirm valid Red/Green evidence, scoped regressions, allowed paths, and no test-oracle
  weakening" by hand: checks the Core had already made at the `implemented` gate and makes again
  at `converged`. The step's context grew with the number of tasks and broke the bench's
  bounded-reads threshold (24 files). The skill now reads the trace from `coverage.yaml` and
  opens an evidence record, task file or source artifact only when a gate error names it or for
  a gap it found; `docs/workflow(.ru).md` say the same. No check moved or weakened.

- **Red is not taken again after Declare.** In the Gemma 31B shakedown cls-g31s5-m02 (M02,
  2026-10-05), with its Green refused in Implement ("Green did not turn the Red tests green"),
  the Worker recorded Red for the task again, three times, and each was accepted as authentic:
  a Red retaken there freezes the tests as they are at that moment, so the frozen-oracle check
  no longer guarded the declared oracle. `deltafuse evidence --phase red` now refuses, before
  running anything, a task that is `implementing`, `implemented` or `verified`, or `declared`
  once the Change has left Declare, and names the way out (green and regression, or `blocked`
  when the declared oracle is wrong); the implement skill says the same. While the Change is
  still in Declare a `declared` task may retake Red: the first version of this guard covered
  that too and left the reference run ref-m02-340 no way out of the next defect.

- **A sibling task's Declare stub does not fail another task's Red.** Nothing commits between
  tasks, so the Core-computed `changed_paths` of every later Red carries the stubs earlier
  tasks wrote in their own Declare. In ref-m02-340 (qwen3.8-27b, M02, 2026-10-05) TASK-002's
  stub `src/ratelimit/policy.py` failed the `declaring` gate for TASK-001 and TASK-003 - and,
  told only the path, the reference hand-edited the wrong Red records. A Red's product paths
  may now be any path a task of the Change (not cancelled) declares in `allowed_paths`, and
  the refusal names the record.

- **`deltafuse artifact write --change` takes the Change id as well as its directory.** In
  the Gemma 31B shakedowns cls-g31s-m02 and cls-g31s3-m02 (M02, 2026-10-04/05) the Worker
  passed `CHG-001-ratelimit-stats-policy` instead of `docs/changes/CHG-001-ratelimit-stats-policy`.
  The writer looked for `<product>/CHG-001-.../change.yaml`, answered that `change.yaml`
  "cannot be read", and the Worker - told its Change was broken - rewrote the Core-owned file
  by hand until the run stalled. A bare Change id (or its unique `CHG-NNN` prefix) now resolves
  to the Change directory under the product's changes path. The queue also halts, as for an
  unreadable file, on a `change.yaml` that parses but has no valid Change `id` (the second
  run's hand-written `change: <id>`), instead of selecting analyze while every write is refused.

- **Cancelling a task is the human's decision.** `deltafuse state --task <id> --status
  cancelled` let the Worker drop a pending or declared task with no condition (observation
  from the reference run ref-m02-338, 2026-10-04): a hard task could simply be cancelled, and
  only an independent hidden suite would notice. `deltafuse state` now refuses `cancelled`
  and names both ways out: the Worker marks a task it cannot do `blocked` and stops; the human
  cancels with `deltafuse decide <change-dir> --task <id> --status cancelled`, behind the
  Human Gate password when the product has one, journaled as a `task` gate receipt. A
  `blocked` task can now be cancelled (by the human only); the halts for a blocked task and
  for an already-green Red that promised a delta name the command.

- **Verification runs the whole suite.** In the Gemma 31B shakedown cls-g31p2-m02 (M02,
  2026-10-04) `tests/test_stats.py` still failed, the Worker left it out of the verification
  command, the run exited 0 and the `converged` gate closed: the gate checked only that a
  verification run existed and passed. It now refuses a run that did not pass every test the
  Change's own records name - the Red tests of every task not cancelled, a superseded task's
  passing tests, each regression run's tests - and a run with no runner report. Over the 26
  verification runs of the bench to date it flags that run and one more (a Red test deleted
  before verification, gemma31-335-rep, 2026-09-26) and no other. The verify skill and
  `docs/workflow(.ru).md` say the same.

- **A Red test that fails on an error in its own code is not Red.** In the reference run
  ref-m02-339 (qwen3.8-27b, M02, 2026-10-05) Declare wrote `assert not (new & NETWORKY_MODULES)`
  with `new` a set and `NETWORKY_MODULES` a tuple: `set & tuple` raises TypeError whatever the
  product does. Red was recorded as `behavioral-mismatch` next to five honest failures, the
  oracle was frozen, and Implement could only prove that no code passes it and halt for the
  human. `deltafuse evidence` now reads each failure from the runner's report (pytest) and
  refuses, as `failure_category: test-own-error`, a test whose failure was raised in the test
  file itself and is a NameError/UnboundLocalError, or a TypeError between built-in types on
  a line that names nothing from the product (no product import, nothing assigned from one,
  no fixture argument, no helper of the test module). The refusal names the test and line;
  the declare skill and `docs/workflow.md` say the same. Over every Red report of the bench
  runs to date (628 failed tests) the rule flags exactly this test.

- **A hand-broken `change.yaml` halts the Change instead of reading as "no work".** In the
  Gemma 31B shakedown cls-g31s-m02 (M02, 2026-10-04) the Worker rewrote `change.yaml` with a
  file tool (front-matter delimiters, no `id`). The queue skipped the unreadable package, so
  `deltafuse next` answered "No ready work" with nothing blocked and the run ended as if the
  Change were done. The queue now reports the package as blocked, says why the file cannot be
  read and that the human restores it. `deltafuse artifact write`, refusing for want of a
  Change id, now also says that only the Core writes `change.yaml`: told only "no valid
  Change id", the Worker had rewritten the file by hand six times. In the same run a refusal
  for a field the artifact kind does not take (`Field 'kind' is not an allowed semantic
  field`) was repeated nine times by the Worker; the refusal now lists the allowed fields.

- **A task whose Red is already-green is closed, not declared forever.** In the Gemma 31B
  shakedown cls-g31g-m02b (M02, 2026-10-04) a "verify the architectural constraints" task
  wrote a test that the earlier tasks had already made pass. `deltafuse evidence` recorded
  `already-green` and said to "return this outcome upstream", which named no command;
  `deltafuse state --status already-green` was refused; the queue selected declare for the
  task again, and a new step's conversation no longer had the advice: seven declare steps in
  a row, after which the Worker hand-edited other tasks' Red records. The documented exit
  (close the whole Change as a no-op) would have thrown away six tasks' work. Owner decision
  2026-10-04: a task with `requirement_delta: none` and an already-green Red becomes
  `superseded` (`deltafuse state <change-dir> --task <id> --status superseded`, allowed from
  pending, declaring or declared and only then; its test stays as regression); a task that
  promises a requirement delta halts for the human, who cancels it or has it declared again.
  `deltafuse next` names the command in its reason, `deltafuse evidence` names it in its
  advice, and the declare skill, `docs/state-machine.md` and `docs/workflow.md` say the same.

- **A declared oracle no code can pass stops the task for the human.** In the reference
  run ref-m02-338 (M02, 2026-10-04) the Worker proved during Implement that two of its own
  Red tests for TASK-004 contradicted the accepted spec; the implement skill said to
  "stop and re-declare it", there is no way back from `declared` to Declare (and a
  re-declared Red could not fail on code Implement already changed), and the queue selected
  implement five times until the runner stopped the run. The skill now says to mark the
  task `blocked` (`deltafuse state <change-dir> --task <id> --status blocked`) and say
  why; the blocked halt's reason says the task waits for the human. Owner decision
  2026-10-04.

- **A design_ref written as the string "null" is refused with the fix.** In the Gemma 31B
  shakedown cls-g31p3-m02 (M02, 2026-10-04) the Worker sent `design_ref: "null"` four
  decompose steps running; the refusal said only that the file 'null' does not exist, and
  each new step had lost the previous one's guess at the cause. The value is still refused;
  the message now says a task without a design has `design_ref: null` or none.

### Changed

- `docs/small-llm-contract.md`: the reference is `qwen/qwen3.8-27b` in bf16 at one named
  provider; the route is fixed in the judge's `qualify/thresholds.md` (`reference.route`).

## [3.3.7] - 2026-10-03

### Fixed

- **A requirement id that starts a heading is an anchor, whatever its prefix.** Only
  `REQ-`, `SC-` and `POL-` ids counted, and nothing said so: in run c336f-m23
  (qwen3.8-27b, M02) the Worker numbered two new capabilities' requirements
  `## US-001 ...` and `## RP-001 ...`, every `spec-delta.md` reference was refused 14
  times with "Anchor not found", and the run stalled in Specify after $1.2. Any
  `## ABC-001 ...` heading is now an anchor, and a refused anchor is reported with the
  anchors the file has.
- **The implemented gate checks that Green passed the Red tests.** `green_covers_red` ran
  only when the Green evidence was recorded, and the record was written even when it
  failed, so a Green recorded over a different test closed the gate. 3.3.5's isolated run
  hid this for pytest Reds frozen per test; a JVM Red (frozen per file, no isolated run)
  had nothing else. The gate now reads the Green record's runner report and refuses a
  Green that did not pass every test in its Red's `tests.failed`, or that has no report.
- **The Red record no longer names conftest files that do not exist.** It listed every
  `conftest.py` candidate on the frozen test's path, absent ones with `sha256: null`, and
  the Worker went looking for them: run c336b-m01 (qwen3.8-27b, M01) failed T6 on
  `git ls-files conftest.py tests/conftest.py`, correctness 100. The candidates follow
  from the test's path, so only existing ones are recorded; one that appears later is
  still refused as added.

## [3.3.6] - 2026-09-30

### Added

- **`advance` runs the write leash itself (audit F7).** Nothing in the lifecycle asked whether the
  write envelope had been checked: it was a command the Worker chose to run, or a git hook that
  fires on commit. `deltafuse advance` now checks the diff against the step's envelope before it
  writes the receipt, when `workflow.leash` is `advisory` or `enforce`. Advisory reports the
  violations (in the result, on stderr and in the journal) and the transition still happens;
  enforce refuses it and writes nothing. A product with no git or no commit is reported
  `checked: false` with the reason and is not blocked. A fresh `init` now writes `workflow.leash:
  advisory` (it was `off`); `off` still turns both the check and the hook off. Advisory never blocks a
  commit, including the first one of a product that has no HEAD yet.
- **`dir/*` as a capability code root (q6).** A `code_roots` entry `dir/*` owns the files lying
  directly in `dir`, not its subdirectories, so a directory whose subdirectories belong to another
  capability can give its own files an owner (`markdown/*` beside `markdown/extensions/`). It was
  a no-op before. Ownership, the disjoint-roots rule and the draft-with-inherited-code stop all read
  it; `dir/*` overlaps only the same `dir/*` and a tree root that is `dir` or above it.

- **`next --json` says how the Human Gate is answered.** A decision or spec `halt` now carries
  `human_check` (`none` or `password`). With no Human Gate password the prompt says to show the
  choices as buttons in the chat. With one, `decide` answers only in an interactive terminal, so the
  halt sets `terminal_required` (and `interactive_only` on each choice) and its prompt lists the
  commands for the human to run in a terminal; the run skill stops there instead of offering buttons.
  A `decide` refused for lack of a terminal prints the command to type. Optional properties of halt
  contract v1, no bump.

- **The frozen Red oracle is a test, not a file.** The freeze of the declared
  oracle (`red_oracle`, a hash of whole test files) refused honest edits: a
  regression test added to the Red file, as Implement is allowed to, the second
  task's Red written into the same file, a reformat. Red now records
  `red_oracle_tests` (format 2): each test in `tests.failed` with digests of its
  normalised AST and of what it relies on in its module (class, fixtures,
  helpers, imported names, `pytestmark`, hooks, autouse fixtures), plus every
  `conftest.py` on its path and the other declared modules, whole. A weakened
  assertion, a deleted or renamed test, `skip`/`xfail`, a replaced fixture, an
  edited or added `conftest.py` on the path are still refused, and the refusal
  names the test or the file. Green also runs the frozen tests on their own with
  pytest (`oracle_isolation`), so a new test that patches the product, or `-p
  plugin` on the command line, no longer carries them. Java is frozen per file,
  not per method, until per-method freezing is verified on a real Maven/Gradle
  run. A Red without a runner report keeps `red_oracle` and the old check.

### Changed

- **`workflow.call_width` is retired (audit F14).** Nothing but the board snapshot ever read it, yet
  the Analyze skill and a code comment each spent a sentence saying it changes nothing. It is gone from
  the shipped config, the lock the installer writes, the board snapshot (`product.call_width`), the
  init scripts and the docs. A config or lock that still has it is accepted and ignored, whatever it
  holds: it is no longer validated and the two files are no longer compared on it.
- **A step closes its gate with one call (audit F15).** Skills told the Worker to run `check-gate` and then
  `advance`, but `advance` checks the gate again itself and drops the first verdict, so every step was
  two decisions for one. The skills now say `deltafuse advance <change-dir> --gate <gate>`, which checks
  and stamps in one call and prints the errors on a refusal. `check-gate` stays as the read-only preview.
  The advisory claim-to-test findings of `workflow.trace_claims: warn` are printed by `advance --gate
  converged` now (the Core still records them in `evidence/verification/trace_warnings.yaml`).

### Fixed

- Audit fixes (F1-F13, F16-F18), one commit each with its root cause: `archive` requires the
  `converged` transition, not only the gate's content (F1); an already-green Red cannot carry the
  `implemented` gate (F2); the `converged` gate reads the `Outcome:` verdict of `verification.md` (F3);
  `decide --spec` validates before it records an acceptance (F6); Declare may write the stub its task
  declared, which a compiled-language Red needs (F8); the Artifact Writer accepts a slice citing the
  spec a draft capability promises (F9); proposing a specification no longer waits on a catalog only
  the human can accept (F10); `leash` in a repo with no commits names the missing commit (F11);
  `.deltafuse/bench.yaml` is Core-owned (F13); three skill sentences that read as the opposite of the
  Core's contract are reworded (F16-F18).

## [3.3.5] - 2026-09-27

### Added

- **`workflow.trace_claims: warn` (P12, experiment, default off).** A converged run can
  still miss a claim of the request: M02 on Gemma 31B reached `converged` with Verify
  green at 53.5-56.1, and `CR-006` (`TokenBucketLimiter` must accept `reject_threshold`)
  was routed, sliced and named in a test, yet the limiter took the parameter through a
  `policy=` object instead of directly - six hidden-suite checks failed anyway. With the
  flag set:
  - `declare` asks a test to name the claim it proves, in its own name (`test_cr013_...`)
    or a `# covers: CR-013` comment; `deltafuse coverage` records which claim each test
    proves in `coverage.yaml`'s new `tests` field.
  - `check-gate --gate converged` also checks a claim's shape directly against the
    source (a method/parameter the request puts on a class that does not define, take,
    or assign it, checked by AST against every `*.py` in the product) - naming a test is
    not proof the claim's shape held.
  - Both are advisory: printed to stderr, never in `errors`, never affects the exit
    code. The Core also writes its own findings to
    `evidence/verification/trace_warnings.yaml` at the `converged` transition, so a
    warning that only reached a terminal cannot be silently walked past before archive.
  - `off` (default) costs nothing: no extra read, no extra key, byte-identical
    `coverage.yaml`. There is no `enforce` yet - promoting the warning to an error waits
    on running this across enough models to trust it.
- **Two catalog rules for a repository adopted with Fuse-Back**
  (`backlog/roadmap/q6-fuse-back`, decision 5(a) and 5(b)), and neither is specific
  to it.
  - `deltafuse validate-config` refuses **active capabilities whose `code_roots`
    overlap** (compared as directory prefixes, the way ownership reads them).
    Draft, deprecated and removed capabilities are exempt, so a partial adoption
    is not blocked. The under-routing detector maps a diff to owners through the
    roots and is blind where two active capabilities share one.
  - The `analyzed` gate **stops a Change routed into a draft capability whose
    `code_roots` hold code**, but only once `project.baseline: accepted`: inherited
    behaviour nobody has characterized is not a law yet. A draft with no code
    there is the new capability a Worker proposes in Analyze (q8) and is not
    stopped, and neither is any draft under the Bootstrap baseline. The test is
    code on disk rather than a non-empty list, because a proposal may name the
    directory it means to create.

### Changed

- **An Artifact Writer call leaves a line in the command journal**, refused or not
  (`cmd: artifact`, `sub`, `kind`, `identity`, `ok`, `refusal`, `errors`). `artifact
  write` was invisible to the journal, so no metric could tell a Worker that fought
  the Writer for twenty calls from one that never touched it. The outputs the Worker
  sees are unchanged.
- **A gate that meets a hand-written structural file names that first.** When the
  schema errors are about a routing, spec-delta, slice or task file that no writer
  produced, the first error says so and gives the `artifact write` call that replaces
  it; a `change.yaml` with several schema errors gets the same kind of note.
  glm-4.7-flash wrote these by hand: the leash refused them, the files stayed, and
  every gate answered with their schema errors (39 x 3 `[deltas -> N]`, 34 for routing).
- **A wrong subcommand says what was probably meant.** `deltafuse artifact_write` (the
  host's tool name, 8 times in two runs) answers `Did you mean: deltafuse artifact
  write`; a typo gets the nearest command.
- **The `format_change_required` hint names both ways** to pass `canonicalize_metadata`
  (the input JSON, or the host tool's argument).

### Fixed

- **A task's evidence is judged by its own step when the step moved on.** Green
  evidence written, the gate advanced and the next step selected in one Worker turn,
  `state` called only afterwards: the task file was not dirty, so the receipt chain
  gave the implement step no task, and its evidence was refused as outside the
  verify envelope (3 refusals per Gemma 31B run). A task whose evidence for the step
  is dirty is the step's task too.
- **A draft capability's spec can be cited before Specify writes it.** The
  `analyzed` gate refused every slice, task and `spec-delta.md` that cited the
  spec of a capability proposed with `deltafuse capability propose`, because
  the file does not exist until Specify - a step after that gate. M02 runs 1
  and 3 of 2026-09-24 proposed both drafts correctly and then stalled on this
  until the supervisor stopped them. The file check now accepts the spec
  paths of drafts (anchor included); it comes back in full at `specified`,
  where the human also has to accept the draft (`draft_spec_files`).
- **The recorded Red category follows the runner's report, as the verdict does.**
  3.3.4 judged Red by the runner's report but still wrote `failure_category` from
  substrings in the log, and the `declaring` gate reads that field: 23 of 44 Red
  records whose report said "the tests ran and failed" were recorded
  `fixture-error` (no `assert ` in the log) or `import-error` (a test importing a
  name that does not exist yet fails with `ImportError` in its body) and were
  refused by a gate the Core had just agreed with. The other way round, a log
  mentioning an assertion made a test that never ran read `behavioral-mismatch`.
  With a report, an authentic Red is now recorded `behavioral-mismatch` and an
  inauthentic one never is.
- **A Red test that cannot load says why and what to do.** A test importing a
  module that does not exist yet at the top of its file (`from ratelimit.stats
  import StatsStore`) fails at collection, and the refusal said only "tests could
  not run". gemma-4-31b M02 was refused nine times and answered by creating the
  module in Declare (25 refusals by the leash for product code). The refusal now
  names the cause (the import at module level) and the fix (import inside the test
  function, so it runs and fails there).
- **`coverage` without routing says what comes first.** glm-4.7-flash ran it
  before writing routing 31 times and was told only "routing.yaml is missing";
  the refusal now names the order (routing, slices, then coverage).
- **The Writer's input file has one place, and a refusal says which.** The
  skills said "put the JSON file under `.deltafuse/tmp/`"; a Worker read that as
  inside the Change directory, and the leash, which exempts only the product
  root's `.deltafuse/`, refused it 224 times in two runs (glm-4.7-flash), about
  half of that model's refusals. The analyze, decompose and specify skills now
  say "at the product root (not inside the Change directory)" and the refusal
  says the same. The leash is not loosened.
- **Red refusals say what to do instead of repeating themselves.** In
  gemma-334-probe M01 the Worker put an option of `deltafuse evidence` after
  `--`; the Core ran it as a program, recorded exit 127 as a `fixture-error`,
  and the gate only said the category was wrong. The Worker then edited
  product code to change a category that was its own typo, was refused seven
  times with no hint why, and the supervisor stopped the run. Now: an option
  after `--` is refused before anything runs or is recorded; the `declaring`
  gate quotes the record's own summary and says product code is not the fix
  (a test calling an API that does not exist yet fails with `AttributeError` or
  `TypeError`, and that is a legitimate Red); the write-envelope refusals in
  declare say that the phase writes tests only.
## [3.3.4] - 2026-09-24

### Added

- **A Change that needs a capability the catalog lacks can be analysed**
  (`backlog/roadmap/q8-new-capability/1-DECISION.md`). It could not before:
  routing refuses a name the catalog does not hold, and `docs/spec/**` is
  writable only in Specify - after the `analyzed` gate - so the only legal
  move was to route into a neighbouring capability. M02 run 1 did exactly
  that and failed every downstream check.
  `deltafuse capability propose <domain>.<name> --summary ... --spec ...`
  adds the entry as a `draft`; routing accepts a draft and checks only the
  shape of its spec path, because Specify is what writes that file. The
  `specified` gate refuses to close while a capability the Change routes into
  is still a draft - the human makes it active when accepting the
  specification - and `converged` checks again, which is the catalog rule q6
  was holding.
  The catalog stays the human's file: no phase gets it in its write envelope,
  and the Core's write is vouched for by a `capability-draft` receipt with the
  digest it wrote, the way `deltafuse state` vouches for a status rewrite.

### Changed

- **Red is what the runner reported, not what its log looked like**
  (`backlog/roadmap/q7-red-evidence/1-DECISION.md`). The Core read the log
  for the substring `assert`, so the same `TypeError` was authentic when
  pytest echoed the source line and refused when it did not: the Worker's
  `--tb=` decided whether its evidence counted, and 52 of the 89 evidence
  refusals of 2026-09-23 came from that. The Core now reads the runner's own
  JUnit XML - it adds `--junitxml` for pytest itself, and finds what Surefire,
  Failsafe and Gradle write anyway - and applies one rule in both
  ecosystems: the tests ran and none passed. What kept a test from running
  (compilation, collection, a fixture) is not Red, and the refusal says which
  tests and why. A runner with no report falls back to the old heuristic, and
  the record shows which path gave the verdict.
  **The two ecosystems spell `<error>` differently** - pytest means "never
  ran", Surefire means "ran and threw" - so each has its own adapter and the
  canonical Java red, a stub throwing `UnsupportedOperationException`, is
  authentic.
- **Green must turn the Red tests green.** The evidence record now carries the
  test ids the runner reported, and a Green run is refused when a test the
  Red record listed as failed is still not passing. Nothing checked this
  before: a Red test with a typo and a Green run of another test read as a
  finished task.
- **Declare on a compiled language is two moves.** A test cannot name what
  does not compile, so the stub comes first and Red is taken against it. Said
  in the contract and in the declare skill.

### Added

- **JVM runners in the authorized-runner allowlist.** `mvn`, `mvnw`, `gradle`
  and `gradlew` with a test goal (`test`, `verify`, `check`,
  `integration-test`) are recognised; flags before the goal (`mvn -B test`)
  are fine, and `mvn deploy` is still refused. Until now the list held
  pytest, tox, npm, cargo and go, so a Java product could stamp no evidence
  at all without configuring `workflow.test_commands` by hand.

### Fixed

- **The runner allowlist identifies a runner by its name, not by its path.**
  `D:\proj\.venv\Scripts\pytest.exe` is pytest; the allowlist compared
  `argv[0]` literally and refused it as a substituted runner. Where pytest is
  not on PATH - the normal case in an isolated environment - this took every
  evidence command a run made: 27 of 27 in one isolated M01 run, 13 refusals
  across the runs of 2026-09-23. A `python -c` one-liner is still refused,
  and the full argv stays in the evidence record.
- The unreachable copy of the `code` branch in `runner_is_authorized` is
  gone; it sat after the branch's `return` and could never run.
- A refused Red record says what the Core read: the last error line of the
  output and why it is not a behavioural failure. This was the largest class
  of refusal in those runs (52 of 89) and the only evidence of it was the
  verdict - the log of a refused attempt is never stored.

### Changed

- **The reference Worker class is a model of up to 40B total parameters, dense
  or sparse** (owner decision 2026-09-23, documentation only). The ban on
  sparse/A3B rested on one observation - that such a model does not finish the
  lifecycle - and on 3.2.0 two of them did, with correctness 100 and T10 = 0.
  An MoE model counts by total parameters, not active ones. `qwen/qwen3.8-27b`
  stays the model the qualification verdict is read from.

## [3.3.0] - 2026-09-23

### Removed

- **`deltafuse bench score` and `deltafuse bench compare`.** The judge moved
  to `deltafuse-bench` (`deltafuse-bench score|compare`): a change to the
  judge must not ride in the same commit as a change to the code it judges
  (roadmap: one harness in deltafuse-bench). `deltafuse bench init` and
  `deltafuse bench journal` stay - a product produces its own journal.

### Fixed

- `deltafuse state --change` read the status table backwards, which let a
  Change return to `specification-proposed` from `specified` and reopen a
  Human Gate the human had answered.
- The stale bugfix shortcut `analyzed -> declaring` is gone: no command could
  take it, and it made `declared` formally reachable without decompose.
- A gate refused only because it waits for the human is counted as
  `human_waits`, not as the Worker's retry.
- `next` carries `skill_path`, so a Worker does not guess where its skill
  lives.

## [3.2.1] - 2026-09-23

### Changed

- Bench scoring: a check may be **advisory**. It costs a fixed slice of the
  score (`ADVISORY_PENALTY`, 3 points) and is listed in `advisory_findings`,
  but it does not fail its stage and stays out of correctness. The first one
  is `no.unexpected.decision`: the reference model proposed a well-founded
  Decision on a case that expects none, which cost it correctness and a failed
  stage - two gating thresholds - for reading the request less sharply than it
  deserved (owner decision 2026-09-23).

## [3.2.0] - 2026-09-22

The first version qualified against the dense ≤40B reference Worker
(`qwen/qwen3.8-27b`): two q0 baseline runs converged with correctness 100.
Roadmap: `backlog/roadmap/README.md`.

### Added

- **The Worker writes structure only through the Artifact Writer** (roadmap
  item 1). `deltafuse artifact write --kind K --change DIR --input FILE`
  creates or updates a task, slice, routing, spec-delta, change field or
  Decision from fields plus a prose body. The Core reads the expected sha256
  itself and defaults `context_budget`, the `change.yaml` index, a Decision's
  `DEC-NNNN` id, owner and date; spec-delta lists merge per slice. Skills
  teach Writer inputs instead of frontmatter; intake scaffolds with
  `deltafuse new`.
- The leash accepts `routing.yaml`, `spec-delta.md`, slices, tasks and
  `docs/decisions/DEC-*.md` only when their bytes match a known writer: the
  Writer's receipt, `deltafuse state` (its receipt now records `sha256`) or
  `decide` (gate journal).
- **Code ownership record** (q4 decision D, phase 1): verification evidence
  carries `ownership` - the capabilities a Change's code entered (through the
  catalog's `code_roots`) that routing did not name, unowned paths, and how
  blind the check is. Observed only; the bench reads it as T9.
- **Optional Human Gate password**: `deltafuse gate-password set|clear|status`
  stores a salted PBKDF2-SHA256 hash; `decide` asks for it interactively before
  any write. Receipts record `human_check`.
- Token counts record their mode; `DELTAFUSE_TOKENIZER_REQUIRED` refuses the
  heuristic. The heuristic is `a04-01`: UTF-8 bytes / 3.75. Default
  framework-controlled budget 64,000 tokens / 24 files.
- Schema-driven Artifact Writer: `deltafuse artifact describe|create|update|validate|update-index` CLI subcommands and typed Python `ArtifactService` for schema-valid Change artifact creation and atomic JSON Pointer updates.
- Bounded artifact reader (`strict_read_artifact`), frontmatter/YAML codec with explicit formatting canonicalization opt-in (`canonicalize_metadata`), product mutation locking, durable transaction receipts, and authority policy enforcement.
- Small-model paired evaluation protocol (`evaluate_artifact_writer.py`), independent semantic oracle, and evaluation corpus (`tests/fixtures/artifact_writer_eval/eval_corpus.json`).

### Changed

- Three gate refusals moved from the Worker to the Core (roadmap item 4, gate
  boxes): the `analyzed` and `converged` gates judge the coverage the Core can
  derive and `advance` writes `coverage.yaml`; `deltafuse evidence` without
  `--changed-path` records the Core-computed changed set; the `allowed_paths`
  refusal names the paths the Change may write instead of a slice field that
  does not exist.
- Gates need every task; tasks follow their Change's phase; gates close from
  the resting status; a bugfix goes from `analyzed` to `decomposed`; ops-route
  tasks are not blocked by the default bounds.
- One writer for `transitions.jsonl`; Core status writes journal first; the
  archive and `journal-head` are written atomically; `decide` writes a verdict
  and its receipt together or neither.
- Skills and schema errors name the whole expected shape; a YAML value with
  `': '` gets a hint to quote it; task files are named exactly after their id.
- The qualification judge moved to `deltafuse-bench`.

### Removed

- Integrity profile `broker-signed`: its HMAC secret lived in the repository.
  A config naming it is refused with a pointer to the Human Gate password.

### Fixed

- `decide --spec accepted` goes through `advance_change`; leaving
  `specification-proposed` needs the human's accepted verdict; a malformed
  spec delta stays with the Worker, not the Human Gate.
- The leash judges the Worker's diff, not the Core's own writes, and recognises
  `deltafuse state` rewrites by their receipt.
- A task receipt is never resumed as an advance; asking for the status a task
  already has is not an error; an intake note a Change already took in is not
  pending.
- Remediated review findings across `AW-21` through `AW-36`:
  - `AW-21`: Core authorization context enforcement, target path containment inside `docs/changes/<change_id>/`, and halted stage rejection.
  - `AW-22`: Semantic field omission checks and reference validation against existing slice, spec, and dependency files on disk.
  - `AW-23`: Bounded strict JSON reader enforcing duplicate key rejection at all depths, closed envelope validation, and exit code mapping.
  - `AW-24`: Fail-closed product pin (`.deltafuse/lock.yaml`) verification and raw byte schema hash provenance in durable receipts.
  - `AW-25`: Update transaction idempotency, committed request recognition without `stale_target`, and conflict detection on modified request payloads.
  - `AW-26`: Atomic same-filesystem staging and `fsync` flush for journal/receipt records, fail-closed corrupt journal recovery, and shared `ProductMutationLock` across Core evidence, state, decide, scaffold, and coverage writes.
  - `AW-27`: Mode-disambiguated small-model evaluation harness with independent oracle checking disk state and gate enforcement directly.
  - `AW-28`: Subprocess hard-kill (`proc.kill()`) recovery validation at prepare/publish boundaries, multi-process lock contention, platform security checks, and isolated built-wheel qualification.
  - `AW-29`: Operation-envelope schema packaged in installed asset bundle for isolated wheel execution without checkout fallback.
  - `AW-30`: Live Core-selected work context authorization bound and recomputed under product lock.
  - `AW-31`: Strict product pin and schema hash verification against installed framework assets.
  - `AW-32`: Unified product mutation lock for Writer and Core callers across OS processes.
  - `AW-33`: Post-publication target read-back and strict schema validation before issuing committed receipts.
  - `AW-34`: Explicit slice ownership and prerequisite reference validation against live disk state.
  - `AW-35`: Substring scoring replaced with AW-35 independent semantic and Core gate oracle (`check_gate`).
  - `AW-36` (`AW-36a`, `AW-36b`): Platform qualification completed and paired small-model evaluation executed with `small_model_v1` adapter evidence under independent oracle.
  - `AW-37`: Enforced strict Change ID existence, format pattern (`^CHG-[0-9]{3,}(-[a-z0-9-]+)?$`), exact directory equality (`file_cid == change_id`), and active stage validation.
  - `AW-38`: Enforced strict product lock hash verification (`^sha256:[a-fA-F0-9]{64}$`) rejecting missing or malformed content hashes.
  - `AW-39`: Implemented RFC 6901 JSON pointer unescaping (`~1`, `~0`), unified patch verification across all artifact kinds including YAML routing, and independent typed semantic verification.
  - `AW-40`: Withdrew synthetic/hardcoded model scores, established honest missing endpoint reporting (`unavailable_no_endpoint`, `open_for_AW-20`), and preserved empty-corpus denominator integrity.
  - `AW-41`: Restored packaged-schema removal and byte-corruption probes under isolated installed wheel fixture returning exit code 5 (`asset_resolution_failed`), with honest open blocker recorded for native POSIX / symlink runner.
  - `AW-42`: Reconciled final source and artifact hashes, audited restored test coverage, and established full qualification baseline.
  - `AW-20`: Published open-acceptance reconciliation report honestly documenting completed capabilities alongside live model and platform prerequisites.
  - `AW-43`: Reconciled literal acceptance criteria across `AW-37`..`AW-42`/`AW-20` in a verbatim criterion ledger; kept `AW41-R3`, `AW42-R3/R4/F1` and `AW40-F1/F2` execution rows open; superseded unsupported "fully verified/all checks remediated" wording without inventing executions. Reporting card only: acceptance remains open and `AW-40`/`AW-41`/`AW-42`/`AW-20` stay in_progress.


## [3.1.0] - 2026-09-16

### Changed

- Nested framework checkout and git slug are `deltafuse` / `vendor/deltafuse` (same token as `.deltafuse` and the CLI). GitHub is `gste/deltafuse`. Do not put the submodule in `.deltafuse/`.
- Framework version unified to `3.0.0` across `VERSION`, `pyproject.toml`, `__version__`, product templates, and version examples in docs (V3-FIX-003).
- `VERSION` is the single machine-readable release source: package metadata reads it dynamically and installers render schema-valid template markers at install time.
- The installer preserves host-owned `AGENTS.md` and `AGENTS.override.md` by default; explicit bridge, preserve, and replace modes define the optional integration path.
- Framework CI and the copied leash workflow use Node 24-compatible `actions/checkout@v5` and `actions/setup-python@v6`.

## [2.5.0] - 2026-09-11

### Added

- Host halt contract (`docs/contracts/halt.md`): `deltafuse next --json` `halt` is the button list (`kind`, `prompt`, `choices`). Non-null `command` is `deltafuse decide …` only; `inspect` is `command: null`. Bench pack and fuse-map UI stay outside this repository. When `halt.kind` is `decision` or `spec`, `envelope` is null and product-code write tools stay off.
- Write envelope (`docs/contracts/leash.md`) on `next --json` and `deltafuse leash`: git diff (or `--file`) must stay inside a ready `envelope.write`. Hosts MUST restrict write-tools to that list; if they cannot, `/run` still calls `leash`. Intake cannot write `src/**`. Product paths with no covering Change are orphans (`docs/spec/**` only after `project.baseline: accepted`). `workflow.leash: advisory` reports the same violations and exits 0. Fresh `init` writes `leash: off`; `enforce` installs a local git hook and copies an optional GitHub Action.
- Human Gate clicks are journaled by `deltafuse decide` (`.deltafuse/gate-journal.jsonl`). `check-gate` rejects DEC/spec `accepted` or `rejected` written by hand.
- `deltafuse evidence` stamps YAML (`recorded_by` + payload hash). `check-gate` targeting / implemented / converged reject a schema-valid file without that stamp.

### Changed

- First-write YAML matches the schemas: claim IDs are `CR-001` (three digits), routing uses `primary_capability`, `change.yaml` has no `provenance` key, and task `id` is `TASK-001`. `check-gate` names the expected key or pattern when the Worker wrote a close synonym.
- README states who DeltaFuse is for versus a lighter spec-driven kit. Through-mode (`/run`) still stops at Human Gates.

## [2.4.0] - 2026-09-10

### Added

- `deltafuse bench` prepares an agent-agnostic Worker sandbox (`M01-cooldown` floor, `M02-policy-stats` frontier) and scores each lifecycle step from a judge pack. No LLM call. Successful `bench init` prints a copy-paste Worker prompt (`deltafuse next`). `bench score` requires `--pack` or `DELTAFUSE_BENCH_PACK` and will not write a scorecard into the sandbox.
- Bench scorecards report a ranking `score` (`0.6 * correctness + 0.4 * process`) only when the retry journal exists; otherwise `score=n/a`. `correctness` is weighted oracle points (hidden tests split; presence / already-past gates excluded). `M01-cooldown` is a floor; `M02-policy-stats` is the frontier case.
- Bench scorecards report `process` / `efficiency` (check-gate journal) and retry counts. Core appends `.deltafuse/bench-journal.jsonl` for every Core CLI command in a bench sandbox (`check-gate` includes `errors`). `deltafuse bench journal` rolls attempts into cycles. Workers are not asked to log retries.
- Through-mode (`/run`): the LLM Worker follows `deltafuse next` in the same session. `next --json` emits `halt.choices` at Decision and spec Human Gates. `deltafuse decide` records the human click. Merge/`git push` stay Human Gates.
- Adapter skills link into a nested framework checkout (git submodule/vendor) instead of recopying on every `init`. `adapters.mode`: `auto` | `link` | `copy`. Copied snapshots remain the fallback when the framework is not inside the product or the OS refuses symlinks.

### Changed

- `M02-policy-stats` intake now names the public API (`peak_rate`, `token_rejects`, `reject_threshold`, `block_seconds`, `src/ratelimit/stats.py`, `src/ratelimit/policy.py`) so Specify is not a password guess against the hidden suite. Passing judge checks no longer report `detail: missing …`.
- `deltafuse bench init` refuses a non-empty existing directory and prints a recreate command; `--force` / `-f` wipes it and installs a clean sandbox.
- Canonical docs, skills, and templates use one-word lifecycle names (`Analyze`, `Declare`, `Verify`) and slash commands `/intake` `/analyze` `/specify` `/decompose` `/declare` `/implement` `/verify`. Historical changelog entries are unchanged.

### Removed

- Mock `deltafuse eval` (one-shot package dump, `src/deltafuse/evals/**`). Worker scoring is `deltafuse bench`. Analysis experiment snapshots stay in git history (`e3e1149`), not in the working tree.

## [2.3.0] - 2026-09-10

### Added

- `deltafuse evidence` runs a product command and writes `evidence/red|green|regression` YAML. Workers do not hand-write exit codes or `failure_category`.
- `deltafuse next` selects the first ready lifecycle step (and `--list` prints the derived work queue). Slash commands without a Change id ask the kernel.
- `deltafuse next --human` prints a checklist from the step contract so a person fills the same Change files (`check-gate`, `evidence`).
- Lifecycle skills bind the Worker (LLM): write artifacts, `check-gate`, then `deltafuse next`. They do not pick the next slash command.
- Named **Core** vs **Worker**. **Process** is the lifecycle, not a runtime role. Human Gates are Process stops, not Worker steps. See `docs/core-and-worker.md`.
- `deltafuse board --json` emits a read-only fuse-map snapshot (`layout` + Change cards). No product writes, no `check-gate` fan-out.
- `deltafuse next` names one Analyze pass (`routing` | one capability `slice` | `coverage`). `analyzed` requires a slice per routing primary capability.
- `deltafuse coverage` writes `coverage.yaml` from routing and slice frontmatter. Workers do not hand-write it. Unknown top-level coverage keys are ignored.
- `deltafuse next` names one Specify slice (`spec_refs` only). `specified` rejects spec-delta paths outside those files.

### Fixed

- `targeting` rejects code-route Red `expected-failure` unless `failure_category` is `behavioral-mismatch` (TEST-004).

## [2.2.0] - 2026-09-10

### Changed

- Lifecycle skills and slash commands are one word: `/intake`, `/analyze`, `/specify`, `/decompose`, `/declare`, `/implement`, `/verify`.
- Renamed the Target step to **Declare**: freeze a Red oracle that states what must become true before Implement. Re-run the installer to regenerate product skill snapshots.

### Added

- Read-only board snapshot contract for fuse-map (`docs/contracts/board-snapshot.md`), including required `layout`.
- Change `route` values `docs` and `ops` (file or schema oracles instead of product pytest).
- Analyze `workflow.call_width` (`narrow` | `medium` | `wide`).

### Fixed

- Specify requires live `docs/spec/**`; `spec-delta.md` alone does not close the gate.
- Task `context_budget` and `PHASE_CONTRACTS` write globs are enforced at FSM gates.

## [2.0.0] - 2026-09-04

### Breaking

- Replaced the four mixed lifecycle skills with seven context-bounded primitives: `/intake`, `/analyze-change`, `/specify-change`, `/decompose-change`, `/target-task`, `/implement-task`, and `/verify-change`.
- Replaced product `docs/inbox/`, `docs/todo/`, and `docs/init/` with `docs/intake/`, Change-owned `docs/changes/<change-id>/tasks/`, and `.deltafuse/config.yaml` baseline state.
- Stopped copying canonical `docs/process/**` into product repositories; products now pin the external framework in `.deltafuse/config.yaml` and `.deltafuse/lock.yaml`.
- Generalized architecture-only ADRs into product, architecture, integration, policy, and operational Decision records with explicit lifecycle status.

### Added

- Typed slice-level Delta projections, capability routing, context budgets, Decision convergence, and cross-artifact verification.
- Version/hash-stamped generated agent adapters for Cursor, Gemini, and universal agent discovery.
- Schemas for Change, capability, Decision, task, and evidence artifacts.
- Product layout validators and Change templates.

### Changed

- Split TDD into Target/Red and Implement/Green operations while retaining executable evidence.
- Preserve completed tasks and evidence inside the archived Change package.
- Formalized `/bootstrap`, `/change`, and `/fix-bug` as workflow Execution Profiles (`docs/roles.md`) composed of canonical primitives rather than monolithic wrapper skills, preserving strict Human Gate boundaries and verifiable evidence at each step.

## [1.2.0] - 2026-09-04

### Added

- Unified ingestion directory `docs/inbox/` (and `docs/archive/inbox/`) as the single entry point for all raw external inputs.
- Streamlined 4-skill suite:
  - `/triage` (`01-triage.md`): Universal intake, Stop-and-Ask analysis, and triage into spec/ADR/tasks.
  - `/audit-spec` (`02-audit-spec.md`): Specification consistency, ADR mirroring, and coverage validation.
  - `/plan-story` (`03-plan-story.md`): Modular specification and spec git diff slicing into atomic tasks.
  - `/implement-task` (`04-implement-task.md`): Universal TDD task execution engine.
- Native skill registration for Google Antigravity / Gemini CLI (`.gemini/skills/`).

### Changed

- Replaced fragmented intake and execution commands with 4 orthogonal skills.
- Unified `docs/todo/<story>/` into single flat task queue (`NN-<slug>.md`).
- Streamlined ADR template to binary `accepted: false/true` status with inlined pros & cons.

## [1.0.0] - 2026-09-03

### Added
- Initial extracted DeltaFuse Specification-Driven AI Engineering Framework.
