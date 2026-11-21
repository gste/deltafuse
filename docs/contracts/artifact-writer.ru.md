# Контракт Artifact Writer v2

**Версия контракта:** 2 (DeltaFuse 3.4, проект П10)
**Схемы хранения:** v3, генерируются из `src/deltafuse/core/model.py`

## 1. Обзор

Artifact Writer — единственный путь Worker записать структурный артефакт Change: один файл, затем одна
запись `write` в журнал Change `docs/changes/<dir>/receipts.jsonl`. Каждый вид, который пишет Worker,
определён один раз, в `src/deltafuse/core/model.py`: место файла, кто выдаёт id, гейт, до которого вид
пишется, и поля (тип, владелец, инструкция). Схема вида в `process/schemas/`, проверки Writer, его отказ
и форма, которую выдаёт `deltafuse next --json`, строятся из этого определения.

```
deltafuse artifact write --kind <kind> --change <change-dir> --input <file.json | -> [--json]
```

Writer не разрешает переходы жизненного цикла: гейты записывает `deltafuse done`, вердикты человека —
`deltafuse decide`. Виды ядра (evidence, coverage, каталог capability, lock) пишут команды ядра, не
Writer.

## 2. Вход

```json
{"identity": "TASK-002", "fields": {"title": "Charge the fee", "allowed_paths": ["src/fee.py"]}, "body": "Prose."}
```

- `identity` — только где артефакт называет Worker: задача (`TASK-NNN`; без него ядро выдаёт следующий
  номер), срез (его capability, `billing.fees`), раздел `spec-delta.md` (capability среза: запись
  заменяет только этот раздел прозы), Decision для правки (`DEC-NNNN`; без него — следующий номер).
  Другой вид из одного файла (`change`, `request`, `routing`) его не берёт.
- `fields` — поля вида, которые пишет Worker. Присланное поле заменяет поле на диске, неприсланное
  остаётся.
- `body` — проза вида с телом; без него остаётся проза на диске.

Путь Worker не передаёт: `target` отказан, как и `request_id` (его нет).

## 3. Что делает одна запись

1. Берёт блокировку изменений продукта и сворачивает журнал Change: повреждённый журнал, закрытый или
   архивный Change останавливают запись (exit 2).
2. Находит вид и место его файла в модели.
3. Читает файл как есть. Его байты должны совпадать с теми, за которые ручается последняя запись,
   называющая путь; иначе файл правили руками, и принимается только запись целиком (все поля вида).
4. Накладывает присланные поля на файл и проверяет Change с новым содержимым на месте: шаг-владелец вида
   открыт (гейт `until` не записан или погашен вердиктом), схема вида и каждая ссылка в остальной Change —
   claims запроса, capability каталога, срезы, задачи (без цикла зависимостей), файлы спеки.
5. Сериализует вид в порядке модели и атомарно заменяет файл. Байты, равные байтам файла, за которые
   ручается запись, — no-op: ничего не пишется, записи нет.
6. Добавляет одну запись в `receipts.jsonl`:

```json
{"kind": "write", "by": "worker", "act": {"artifact": "task", "id": "TASK-002", "operation": "create",
 "fields": ["allowed_paths", "title"]}, "paths": {"docs/changes/CHG-001/tasks/TASK-002.md": "<sha256>"}}
```

Запись, прерванную между файлом и записью журнала, завершает та же запись снова: байты уже на месте,
добавляется только запись. Журнала транзакций, request id и восстановления нет (локальный
`.deltafuse/journal/` прежних версий удаляет `deltafuse init --force`).

`deltafuse next --json` выдаёт вход вида, который пишет требование, как `form`: известное ядру заполнено,
остальное — заполнитель, допустимые значения — в `choices`, инструкции полей — в `fields`, для Decompose
и Specify — вычисленная разность спецификации Change. Отказ (exit 1) печатает ту же форму с `errors` по
путям полей.

Гейты больше не читают схему вида Worker: `open.package` требует только, чтобы байты каждого файла были
теми, за которые ручается его последняя запись (или допуск человека); файл, написанный руками, так и
называется.

## 4. Виды и поля

Виды, их места и поля Worker — из модели; таблица генерируется из неё (tests/unit/test_model_schemas.py,
`DELTAFUSE_UPDATE_DOCS=1`).

<!-- generated: kinds -->
| kind | file | written until | Worker fields | Core fields |
|---|---|---|---|---|
| `change` | `change.yaml` | `analyzed` | `title`, `intent` (until `intake`), `route` | `schema_version`, `id` |
| `request` | `request.md` | `intake` | `sources`, `claims`, `claims.kind`, `claims.text`, body | `change` |
| `routing` | `routing.yaml` | `analyzed` | `claims`, `claims.primary_capability`, `claims.related_capabilities` | `change` |
| `slice` | `slices/{id}.md` | `analyzed` | `spec_refs`, body | `id`, `change`, `claims` |
| `spec-delta` | `spec-delta.md` | `specified` | body | `change` |
| `task` | `tasks/{id}.md` | `decomposed` | `slice`, `title`, `depends_on`, `requirement_delta`, `spec_refs`, `allowed_paths`, body | `id`, `change` |
| `decision` | `docs/decisions/{id}.md` | while proposed | `title`, body | `id`, `status`, `change` |
<!-- /generated -->

## 5. Отказ

Отказанная запись ничего не меняет и выходит с 1. С `--json` она печатает `{"ok": false, "form": {...}}`:
форму вида — вход с заполненным известным ядру, допустимые значения (`choices`), инструкцию каждого поля —
и `errors`, по одной на путь поля:

```json
{"path": "/claims/CR-009", "message": "'CR-009' is not a claim of request.md; valid: CR-001, CR-002"}
```

## 6. Коды выхода

- `0` — записано или no-op.
- `1` — отказ: форма с ошибками.
- `2` — запись не запускается: нет продукта или Change, pin продукта не держится, вход — не JSON,
  журнал повреждён, Change закрыт.
