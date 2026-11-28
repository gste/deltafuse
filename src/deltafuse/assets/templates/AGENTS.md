# Agent Instructions

This product repository uses the DeltaFuse framework version pinned in `.deltafuse/lock.yaml`.

## Product sources

- Required behavior: `docs/spec/**`.
- Active Changes and tasks: `docs/changes/**`.
- Questions and rationale: `docs/decisions/**`.
- Raw input: `docs/intake/**`.
- Project configuration: `.deltafuse/config.yaml`.

Load `/run` for through-mode: follow `deltafuse next` and `deltafuse done` in the same session until a Human Gate or nothing ready. Do not wait for the human to paste `/analyze` … `/verify`. Load a single lifecycle skill (`/intake`, `/analyze`, `/specify`, `/decompose`, `/declare`, `/implement`, `/verify`) only to run that one step.

The Worker protocol: `deltafuse next --json` names the one requirement that does not hold, whose it is, the `instruction` and the commands (`do`); the Worker does it - writing only what `write` lists - and ends with `deltafuse done <change-dir>`, which records what now holds and answers the same way. `deltafuse issue <change-dir> [--task <id>] --note "<what is wrong>"` raises what the Worker cannot solve in its step (a declared oracle no code can pass, a routing that misses a capability); `next` then halts for the human. The Core (`next`, `done`, `evidence`, `decide`) selects the step, records it and the human's click; the Worker (LLM skill or human) writes Change artifacts. Do not pick the next lifecycle step from chat. Do not auto-accept Decisions or merge. When `next` returns a `halt` of kind `decision`, `spec`, `plan` or `blocked`, present `halt.choices` in the host multiple-choice UI and wait; then run only the matching `choice.command` (`deltafuse decide …` or `deltafuse return …`). `inspect` means stop (`command` is null). Never `git push`. After `project.baseline: accepted`, set `workflow.leash: enforce` and re-run the installer so a git hook runs `deltafuse leash`. The host MUST restrict write-tools to the step's `write`; if it cannot, still run `deltafuse leash <change-dir>` before leaving the step; every gate judges the step's writes and the Change's write set itself. A change outside every Change is the human's: `deltafuse decide <product-root> --allow <path> --note "<why>"`, committed with the record it writes - never `git commit --no-verify`. When no Change is active, `next` may ask for `deltafuse check <product-root>` (`product.check`): after a merge it judges what the closed Changes pinned and runs the whole suite; a red check writes `docs/intake/check-*.md`, which `next` then proposes as a bugfix Change. Intake MUST NOT write `src/**`. Fuse-map UI and Cursor buttons live outside this product's Core pin.

Do not edit adapter skills under `.agents/skills/**`, `.cursor/skills/**`, or `.gemini/skills/**` (copied snapshots or links into the pinned checkout). Recreate them with the DeltaFuse installer and validate them against `.deltafuse/lock.yaml`. After a submodule update, linked skills are already live; re-run the installer with `--force` only to refresh the lock.

Repository-specific build, test, security, and style conventions may be added below. They must not redefine the DeltaFuse lifecycle or product behavior.

Never run `git push`, destructive git commands, or commit secrets as an autonomous agent.
