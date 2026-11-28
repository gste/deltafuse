# Halt contract (DeltaFuse ↔ host)

[**English**](halt.md) | [Русский](halt.ru.md)

Machine schema: [halt.schema.yaml](halt.schema.yaml) (contract v2).

This is the **producer-canonical** host contract. Cursor, an IDE, or any orchestrator pins the same schema. It is not a product artifact schema and the installer must not copy `docs/contracts/**` into a product.

Producer commands: `deltafuse next --json` and `deltafuse done <change-dir> --json` (the same answer plus `recorded`). Python: `deltafuse.core.protocol.build_halt` via `next_payload`. Apply a click with the choice's command: `deltafuse decide` (a verdict) or, since 3.4, `deltafuse return` (the human sends the Change back to a step, with the reason). Core does not draw buttons, does not auto-accept, and does not `git push`.

`halt` is either a JSON object that validates against this schema, or JSON `null`. `null` means a Worker's requirement is selected (or nothing is left): run that skill, no buttons.

## Roles

| Party | Where | Duty |
|---|---|---|
| Producer | DeltaFuse Core | Emit `halt` that validates. Own `kind`, `prompt`, and `choices`. Never include merge/`git push`. |
| Consumer | Host (Cursor, IDE, bot) | Render `choices` as buttons. Wait. Run only `choice.command`. Never let the Worker pick. |
| Worker | LLM or human filling Change files | Stops at a Human Gate. Does not choose `halt.choices`. |
| Store | Product git | Owns Decisions, spec, Change files. `decide` writes the recorded click. |

## Host MUST

| Need | Source | MUST |
|---|---|---|
| Whether to show buttons | `halt` | Object → show buttons. `null` → run the selected requirement (`skill_path`, `instruction`, `do`), no buttons. |
| Button list and labels | `halt.choices[].label` | Render every choice. Do not add Merge / Push / Accept-all. |
| What to run on click | `halt.choices[].command` | Non-null: run that string as-is from the product root. `null` (`id: inspect`): stop. Do not call `decide`. |
| How the human answers | `halt.human_check`, `halt.terminal_required` | Optional, on `decision` and `spec`. `none`: a click runs `command`. `password`: `terminal_required` is true and each runnable choice has `interactive_only`; the host MUST NOT run `command`, it shows it to the human, who runs it in a terminal and types the password (`decide` refuses a non-terminal). The Worker never answers. |
| Who may click | Human | Wait. Do not let the Worker select a choice from chat. `decide` records the click; it is not auto-accept. |
| Bench pack | Judge host / `--pack` / `DELTAFUSE_BENCH_PACK` | Keep oracle and hidden suite off the Worker sandbox and off generated adapter skills. |
| Board UI | Other repository | Read `deltafuse board --json` ([board-snapshot](board-snapshot.md)). Do not draw a board in this repo. Fuse-map UI and Cursor buttons live outside `src/deltafuse/**`. |
| Write envelope at Human Gate | `write` on the same `next --json` | When `halt` is an object, `write` is empty. MUST NOT enable product-code write tools while these buttons are showing. See [leash.md](leash.md). |

## Transport

```text
deltafuse next <product-root> --json
deltafuse decide <change-dir> --decision DEC-0001 --status accepted --note "<the answer>"
deltafuse decide <change-dir> --spec --status accepted
deltafuse return <change-dir> --to specify --note "<why>"
```

| Rule | MUST |
|---|---|
| `--json` | The **only** stdout content is one JSON object (UTF-8). Diagnostics go to stderr. |
| Ready Worker step | Exit `0`, `halt` is `null`, `change`, `step` and `requirement` name it (`owner: worker`). |
| Human Gate / nothing left | `halt` validates against this schema. Exit `1` for `decision`, `spec`, `plan` and `blocked` (the requirement's `owner` is `human`); a `blocked` halt carries the `deltafuse decide` and `deltafuse return` choices that answer it. Exit `0` with `kind: done` when nothing is left. Exit `2` when the product cannot be read. |
| Non-null `command` | Starts with `deltafuse decide ` or `deltafuse return `. Host MUST NOT treat `prompt` as a command. A `<placeholder>` in it (`--note "<why>"`) is the human's text: the host asks for it before running the command. |
| Stable choice ids | `accept-spec:<CHG>`, `return-specify` (spec); `accept-plan:<CHG>`, `return-decompose` (plan); `accept:<DEC>`, `reject:<DEC>` (decision); on a Worker's issue (`blocked`, requirement `open.issues`): `return-declare:<task>`, `return-implement:<task>`, `return-<step>`, `cancel:<task>`, `dismiss:<seq>`, `close-rejected`. A host answers by id. |
| `covers` (spec) | Optional (3.4): what the human accepts - `difference` (each section: `added`, `modified`, `removed`) and `cited` (each section the delta and the slices cite, with its digest). |
| `id: inspect` | `command` is JSON `null`. Stop through-mode. |
| Side effects of `next` | Zero product writes. `decide` is the only Core write for a Human Gate click. |
| Gates | A DEC `accepted` / `rejected` without the human's `decide` record (the Change's `receipts.jsonl`; a Decision without a Change: `.deltafuse/receipts/`) halts every gate; the specification is accepted only by its `decide` record. Editing markdown is not a click. |

## Compatibility

The parent `next --json` answer uses `schema_version: 2` (3.4). That integer is **not** `change.yaml` `schema_version` (that is `3`). This halt schema versions independently via `$id` `.../halt/v2`.

**v2 (3.4, owner's decision 2026-11-26)** changes from v1:

- a choice's `command` matches `^deltafuse (decide|return) ` - since 3.4 a click can also send the Change back to a
  step (`deltafuse return <change> --to <step> --note "<why>"`), not only record a verdict;
- choice ids are stable (the table above) - a host answers by id;
- a `spec` halt may carry `covers` (what the human accepts).

A host built for v1 MUST be updated: it ran only `deltafuse decide …` and refuses (or, worse, ignores) the `return`
buttons a halt now carries.

| Change | What to do |
|---|---|
| Add optional property on `halt` or a choice | Keep the version. Host MUST ignore unknown keys. |
| Rename, remove, or change meaning of `kind` / `choices` / `command` | Producer MUST bump the halt contract (v3). |
| Host sees a `kind` it does not know | MUST fail visibly. MUST NOT guess a click. |
| Host sees `command` that is not `deltafuse decide …`, `deltafuse return …` or `null` | MUST refuse to run it. |

## Consumer MUST NOT

- Let the Worker pick a halt choice.
- Auto-accept Decisions, spec, merge, or `git push`.
- Invent extra buttons (merge, push, skip gate).
- Copy the bench pack (`oracle.yaml`, `hidden_suite`) into the Worker sandbox or adapter skills.
- Parse `docs/changes/**` to build a board; use [board-snapshot](board-snapshot.md).
- Implement fuse-map UI or IDE buttons inside `src/deltafuse/**`.

## Producer MUST NOT

- Emit a choice whose `command` is merge, `git push`, or anything other than `deltafuse decide …` / `deltafuse return …` / `null`.
- Auto-accept a Decision or specification.
- Put oracle, hidden-suite results, or spec bodies in `next --json`.
- Draw buttons or a board in Core.

## Example (`kind: decision`)

```json
{
  "kind": "decision",
  "prompt": "A Decision is a Human Gate. Present these choices and wait. Do not pick.",
  "choices": [
    {
      "id": "accept:DEC-0001",
      "label": "Accept DEC-0001: Pick a store",
      "command": "deltafuse decide docs/changes/CHG-001-example --decision DEC-0001 --status accepted --note \"<the answer>\""
    },
    {
      "id": "reject:DEC-0001",
      "label": "Reject DEC-0001: Pick a store",
      "command": "deltafuse decide docs/changes/CHG-001-example --decision DEC-0001 --status rejected --note \"<the answer>\""
    },
    {
      "id": "inspect",
      "label": "Stop and inspect",
      "command": null
    }
  ]
}
```
