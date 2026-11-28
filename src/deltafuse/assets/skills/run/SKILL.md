---
name: run
description: Run the DeltaFuse Process through-mode. Follow `deltafuse next` and `deltafuse done` in this same session until a Human Gate or there is nothing ready. Use as the default Worker entry instead of pasting each slash command.
---

# Run

Stay on the Process without waiting for the human to paste `/analyze`, `/specify`, `/decompose`, `/declare`, `/implement`, or `/verify`.

This file binds the Worker to an LLM. It is not the Core. The Core owns the lifecycle: it computes what is next from the gate table and the Change's records, and it records what holds. The Worker has two lifecycle commands, `deltafuse next` and `deltafuse done`; everything else it runs writes content (`deltafuse artifact write`, `deltafuse evidence`, `deltafuse capability propose`). Through-mode is not a lifecycle step and not a Human Gate.

## Worker (LLM)

1. Run `deltafuse next --json` at the product root. When the requirement is written with the Artifact Writer, the answer carries its `form`: the input with what the Core knows filled in, the valid values (`choices`), each field's instruction; a refused write answers with the same form and its `errors`.
2. If `halt` is null and `change` names a Change: load the skill at `skill_path` and do `instruction` - the commands in `do`, in order, writing only what `write` lists. The last command of every `do` is `deltafuse done <path>`. The Worker never writes a test command: `deltafuse evidence` takes none, and `run` shows the command the Core builds from the human's `workflow.tests`, the tests it selects and its timeout. When `requirement.owner` is `core`, the next `done` runs it (the whole suite - minutes on a large build).
3. `deltafuse done <path>` records what now holds and answers with the same object as `next` for that Change, plus `recorded`. Follow that answer as you followed `next`: exit 0 - go on with what it names; exit 1 with `errors` - fix what they say, then `done` again; exit 1 with a `halt` - step 5; exit 2 - the product or the Change cannot be moved (another Core pinned, a damaged journal, a closed Change): stop and show the message. Do not choose the next slash command yourself.
4. If `change` is null and `requirement.id` is `product.check`, run `deltafuse check <product-root>` (the whole suite once - minutes on a large build), then `deltafuse next` again: a red check writes an intake the next answer proposes a Change for. If `change` is null and `intake_pending` is true, load `/intake` and open the Change for the waiting source with the `do` command (`--intent` as it names it). If `intake_pending` is false, only run `/intake` when the human already stated a new Change in this chat. Otherwise stop. Do not invent a Change.
5. A `halt`:
   - `decision`, `spec` or `plan`: present `halt.choices` in the host multiple-choice UI. Wait. Do not pick. After the human clicks, run only `choice.command` (never invent accepted/rejected), with the human's own text for a `<placeholder>` in it (`--note "<why>"`). `inspect` (`command` null) means stop. If `halt.terminal_required` is true (the product has a Human Gate password), do not offer buttons and do not run any command: tell the human the commands from `halt.prompt` to run in their own terminal, and stop. Then go back to step 1.
   - `blocked`: stop. Show `instruction` and the choices; the human answers with `deltafuse decide` or `deltafuse return`.
   - `done`: stop. Merge/push is a Human Gate. Do not git push.
6. If you cannot do what the step asks - the declared oracle of a task is wrong (record Green against it first), the routing misses a capability, the instruction contradicts the specification, a closed step must change - raise it: `deltafuse issue <path> [--task <id>] --note "<what is wrong>"`, and stop. `next` halts for the human, who returns the Change to a step, cancels the task, dismisses the issue or closes the Change. Never run `deltafuse return` or `deltafuse decide` yourself.
7. Run `deltafuse leash <path>` (the Change directory) if the host cannot restrict write tools to `write`; every gate judges the step's writes and the Change's write set itself. That is not a substitute for the git hook. Never commit with `--no-verify`: a change outside every Change is the human's, allowed with `deltafuse decide <product-root> --allow <path> --note "<why>"`.
8. Never run `deltafuse decide` yourself unless the human answered a halt choice in this turn. Do not auto-accept Decisions or merge. Never close a Change, and never write a status: there is none - the human closes a Change with `deltafuse decide <change-dir> --close`.

## Halt

Human action is required only for a Decision, the specification, the plan, the Worker's issue, or a blocked Change. `deltafuse decide` records the human's click; it is not auto-accept.
