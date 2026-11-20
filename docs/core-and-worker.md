# Core and Worker

[**English**](core-and-worker.md) | [Русский](core-and-worker.ru.md)

**Process** is the lifecycle we follow (`Intake -> Analyze -> Specify -> Decompose -> Declare -> Implement -> Verify`). It lives in [workflow.md](./workflow.md). Process is not a runtime role.

Two runtime roles sit on that Process. Do not mix them.

| Name | Russian | What it is | What it is not |
|---|---|---|---|
| **Core** | Ядро | The machine that enforces the Process: the gate table, records, evidence, `next`, `done`, closing, `board` | An LLM. A person filling Change files. The Process description itself |
| **Worker** | Воркер | LLM **or** human who writes the Change artifacts for the current step | A CI/OS job. The work queue. A Human Gate. The thing that chooses the next step or classifies Red/Green |

The Core is the kernel CLI: `deltafuse next` (the first requirement that does not hold, and whose; `--explain` lists every gate), `done` (records what now holds: a step's bit, each gate, the close), `evidence`, `decide`, `board`, and `artifact write`. It stores no status: a Change's state is folded from its journal (docs/state-machine.md). It reads product git and provides a typed Artifact Writer serialization service for atomic file updates. It does not invent claims, spec prose, tasks, or product code. It does not call a model.

The Worker reads what the step allows and writes only that step's files. Same paths for LLM and human. Skills (`process/skills/*/SKILL.md`) bind the Worker to an LLM. `deltafuse next --human` binds the same step to a person. There is no second process for humans.

```text
Worker  --Change files only-->  Product git
Core    --next / done / evidence / decide-->  Product git
Core    --halt if gate fails-->  Worker
```

## Why "Worker" and not a CI worker

In this repository **Worker** always means the step executor (`llm | human`). It is not:

- a GitHub Actions / queue job;
- an OS worker process;
- the requirement `deltafuse next` names — that is Core;
- a **Human Gate**.

If a sentence is about jobs, queues, or merge, do not say Worker.

## Human Gate is not a Worker

A **Human Gate** (DEC / spec accept / merge) is a stop in the Process. Only a human may pass it. Filling `/analyze` or `/declare` as a person is Worker work. Accepting `DEC-*` is Gate work. Same human, different hat. The Core must not auto-accept Gates. The Worker must not pretend a Gate is a step.

What the Core can verify: a verdict was written by `deltafuse decide`, which records a receipt bound to the bytes answered, and nothing changed it since. It cannot tell who ran `decide`. Without a Human Gate password (`deltafuse gate-password set`) a Worker that runs `decide` itself passes the Gate, and its receipt reads `human_check: none` like the human's. With one, `decide` reads the password only from an interactive console (`human_check: password`); the password file is still a file in the working tree, so a Worker that moves it aside answers with `human_check: none` again. Read `human_check` in the `decide` record of the Change's journal (`docs/changes/<dir>/receipts.jsonl`); against a Worker that edits files on purpose, isolate it on the host.

## What the Core does not stop

The Core is built against a Worker that errs, not one that attacks it. It refuses what a model reaches by mistake or while trying to get to green: a partial test run, a test file run directly, a weakened test, a relaxed leash, widened task paths, a write outside its Change's write set, a junk or hand-written record, a hand-edited `coverage.yaml`. A Worker with the same shell as the human can still forge on purpose, and the Core does not claim otherwise:

- The Core's records - a Change's `receipts.jsonl` (`gate`, `done`, the Artifact Writer, `decide`, `archive`, `capability propose`), its manifests, and the product-level records in `.deltafuse/receipts/` - are not keyed: a crafted one has the Core's shape. Their chain (`seq`, `prev`, `digest`) catches a record lost, reordered or edited by accident (a bad merge, a hand edit), not a forger. A `done` bit says only that the Worker said the step is done, as `advance` did: an early `done` in an open step (Decompose after its first task) is the Worker's error, not refused. Moving the gate-password file aside answers a Gate with `human_check: none`.
- The isolated Red oracle run drops `-p`, `-o addopts`, unfrozen `-c` files and `PYTEST_ADDOPTS`/`PYTEST_PLUGINS`; a plugin installed as a package entry point still loads.
- A clean `git merge` runs no `pre-commit` hook; removing the lock in a `--no-verify` commit makes the branch one without DeltaFuse.
- Environment failures of a Red are recognised from pytest's report only; on the JVM a missing resource or `NoClassDefFoundError` reads as a behavioural failure.
- Only a bare interpreter (`python <file>.py`, `python -c`) is refused as a report-less runner; `tox`, `npm test` and the like still run without a report. Without `workflow.test_commands`, "the whole suite" is judged heuristically.
- A runner with no report the Core reads (`npm test`, `cargo test`, `go test`) is judged by its exit code, and so is a script the human declares in `workflow.test_commands` that does not name its runner (`python run_tests.py`), whatever it runs. Reading Gradle reports is not verified on a real build; a Kotlin test class in a file of another name is matched only when that file is declared.
- Accepting a specification binds the text of the sections the spec delta and the slices cite, not the rest of `docs/spec/**`: a requirement nobody cited can still be edited after the verdict (the leash under an accepted baseline judges it). A Change that skipped Specify is compared with the whole tree as it was at its Intake.
- A product installed from the wheel pins the digest of the bundled assets (`assets/manifest.json`), not of the Core's code; a source checkout pins both.
- The leash does not list a directory git ignores as a whole (`target/`, `node_modules/`, an ignored `__pycache__/`): what is written there is not judged. `.gitignore` itself is judged.
- The leash judges the result of a diff, never the commits on the way (3.4 П2): a write outside every write set reverted in the same branch is not seen, and a step that wrote a file and restored it before its gate is not seen either - the phases are judged at the gates, by the manifests, not between them.
- Inside a Change's write set the leash does not tell the human's hand from the Worker's (structural artifacts aside, which need the Writer's record). A Change that did not act in a diff covers nothing in it: an edit of its paths outside the range where it acted is refused. On the main branch the merge-base is HEAD, so what is committed there is the base and only the uncommitted is judged; CI judges the range.
- An allowance (`deltafuse decide --allow`) is a record without a key like the others: where no Human Gate password is set, a Worker can write one itself. A file a Writer input left inside a Change directory under `.deltafuse/` is not refused (the manifest leaves `.deltafuse/` out, and the Change's directory is in its set).
- The hook does not judge a commit with no parent, nor a commit or range whose base has no `.deltafuse/lock.yaml` (the one that installs DeltaFuse).
- Without a usable base commit the CI leash template judges only the head commit against its parent, and says so in a workflow warning.
- In a subdirectory of a git repository `done` reports `leash not checked` and does not block; `init`, `leash` and `validate-layout` refuse the layout.
- The missing-hook warning (`leash`, `next`, `validate-layout`) is silent when `CI` is set: a Worker shell that sets it hears nothing about a clone whose commits nobody judges.
- A Change that skipped Specify converges only while `docs/spec/**` is what it was at its Intake, whoever changed it: another Change that lands a specification edit meanwhile stops it, and the way out is a gap reopen or an accepted specification of its own.

The backstop for all of these is outside the Worker's reach: the CI leash job, the human's review of the diff, and host isolation of the Worker.

## Through-mode

Default LLM Worker entry is `/run`. The Worker calls `deltafuse next`, loads the named skill, does the instruction, ends with `deltafuse done`, and continues in the same session from `done`'s answer. The human does not paste each slash command.

The loop stops only when:

1. `halt.kind` is `decision` — present `halt.choices`, wait, then `deltafuse decide --decision …`.
2. `halt.kind` is `spec` — present `halt.choices`, wait, then `deltafuse decide --spec …`.
3. `halt.kind` is `blocked` (a task or Change only the human answers) or `done` refuses with errors the Worker cannot fix, or the human chose inspect — stop so they can look, then restart `/run` or the named step.

The host button list is the [halt contract](./contracts/halt.md). `deltafuse decide` records the click; it is not auto-accept. Core does not draw UI. Merge and `git push` stay Human Gates; through-mode must not push. The write allow-list is [envelope](./contracts/leash.md): the host MUST restrict write-tools to the step's `write`. If it cannot, `/run` still calls `deltafuse leash` before leaving the step (not a substitute for the git hook). Fuse-map UI and Cursor buttons live outside `src/deltafuse/**` and read [board-snapshot](./contracts/board-snapshot.md).

Single-step slash commands remain for restarting one step after a problem.
