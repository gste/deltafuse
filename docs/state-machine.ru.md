# State Machine

[English](state-machine.md) | [**Русский**](state-machine.ru.md)

С 3.4 ни Change, ни срез, ни задача не хранят статус. Состояние Change **сворачивается** из его журнала (`docs/changes/<dir>/receipts.jsonl`) и фактов на диске; одна таблица гейтов (`src/deltafuse/core/gates.py`) определяет, что требует каждый гейт. Первое невыполненное требование отвечает на оба вопроса: что дальше и чьё это (`deltafuse next`) и можно ли записать гейт (`deltafuse done`).

Перемещение файлов **не используется** для кодирования состояния. Единственное перемещение - закрытие Change: перенос пакета в `docs/archive/changes/`.

---

## Project Baseline State

Глобальное состояние проекта определяется в `.deltafuse/config.yaml`:

```yaml
project:
  baseline: draft | accepted
```

| Состояние | Описание | Ограничения |
|---|---|---|
| `draft` | Профиль **Bootstrap**: проект находится на этапе первичной инициализации, выделения доменов/возможностей и формирования базовой спецификации. | Продуктовая реализация (код) заблокирована. Разрешены только Intake, анализ и спецификация. |
| `accepted` | Базовая спецификация принята человеком. Проект находится в регулярной разработке. | Разрешён полный цикл разработки Change. Любые доработки и создание новых сервисов идут как Change. |

---

## Гейты и требования

Жизненный цикл `Intake -> Analyze -> Specify -> Decompose -> Declare -> Implement -> Verify` закрывает семь гейтов по порядку: `intake`, `analyzed`, `specified`, `decomposed`, `declared`, `implemented`, `converged`. Гейт - упорядоченный список требований; общий префикс `open.*` проверяется первым. У каждого требования владелец:

- `worker` - работа Worker: `missing` (ещё не сделано) или `errors` (на диске неверное);
- `human` - отвечает только человек: `next` останавливается (`decision`, `spec`, `plan`, `blocked`) и предлагает команды `deltafuse decide` и `deltafuse return`;
- `core` - Core делает это сам при записи гейта (coverage, предупреждения trace).

Intake, Decompose и каждый срез Specify - открытые шаги: только Worker знает, что написал последний claim, задачу или требование. Их требование - *бит*, запись `done` шага (и среза); он стоит последним в гейте, поэтому сначала называются факты. Требование с единицей (capability, срез, задача) выполнено, когда выполнено для каждой; называется первая невыполненная, задачи по порядку `depends_on`.

Таблица ниже сгенерирована из кода (тест держит её равной `render_table_markdown()`).

<!-- generated: gate table -->
**Prefix `open.*`** (every gate)

| id | owner | unit | fact |
|---|---|---|---|
| `open.pin` | human | - | the lock pins this Core |
| `open.legacy` | human | - | no 3.3 journals |
| `open.chain` | human | - | the Change's journal is intact |
| `open.change` | human | - | change.yaml reads, with a valid id |
| `open.tests` | human | - | `workflow.tests` can build this route's runs |
| `open.issues` | human | - | no issue of the Worker the human has not answered |
| `open.package` | worker | - | Worker files are their last record's bytes |
| `open.decisions` | human | - | no proposed Decision of this Change |
| `open.decisions_recorded` | human | - | every decided Decision has its `decide` record |

**`intake`** (step intake)

| id | owner | unit | fact |
|---|---|---|---|
| `intake.request` | worker | - | request.md holds claims |
| `intake.changed` | worker | - | the claims differ from what the human returned |
| `intake.done` | worker | - | `done` of Intake (bit) |
| `intake.phase` | worker | - | the intake step changed only what it writes |
| `intake.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`analyzed`** (step analyze)

| id | owner | unit | fact |
|---|---|---|---|
| `analyzed.routing` | worker | - | routing.yaml |
| `analyzed.slices` | worker | capability | a slice per primary capability |
| `analyzed.draft_code` | worker | - | no draft capability over code |
| `analyzed.changed` | worker | - | routing and slices differ from what the human returned |
| `analyzed.coverage` | core | - | coverage derives |
| `analyzed.phase` | worker | - | the analyze step changed only what it writes |
| `analyzed.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`specified`** (step specify)

| id | owner | unit | fact |
|---|---|---|---|
| `specified.slice` | worker | slice | `done` of each slice's Specify (bit) |
| `specified.delta` | worker | - | the spec delta passes the machine checks |
| `specified.changed` | worker | - | the difference and the prose differ from what the human returned |
| `specified.verdict` | human | - | with a difference, or an expectation and none: the human accepted this specification |
| `specified.drafts` | human | - | the routed capabilities are active |
| `specified.phase` | worker | - | the specify step changed only what it writes |
| `specified.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`decomposed`** (step decompose)

| id | owner | unit | fact |
|---|---|---|---|
| `decomposed.tasks` | worker | - | a task for every slice |
| `decomposed.delta` | worker | - | every section the Change adds or modifies has a live `changes` task |
| `decomposed.spec` | worker | - | the accepted specification stands |
| `decomposed.bounds` | worker | - | the tasks' paths inside their slices' bounds |
| `decomposed.ownership` | worker | - | the tasks' paths in the primary capabilities' code |
| `decomposed.changed` | worker | - | the write set differs from what the human returned |
| `decomposed.done` | worker | - | `done` of Decompose (bit) |
| `decomposed.plan` | human | - | the human accepted this write set (`plan` in workflow.human_gates, or a task names a test the Change found) |
| `decomposed.baseline` | core | - | the suite on the gate's tree, nothing unexpected |
| `decomposed.phase` | worker | - | the decompose step changed only what it writes |
| `decomposed.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`declared`** (step declare)

| id | owner | unit | fact |
|---|---|---|---|
| `declared.live` | human | - | a live task |
| `declared.contradiction` | human | task | no already-green Red against a delta |
| `declared.red` | worker | task | an authentic Red per task |
| `declared.changed` | worker | task | a returned task's oracle differs from what the human returned |
| `declared.spec` | worker | - | the accepted specification stands |
| `declared.phase` | worker | - | the declare step changed only what it writes |
| `declared.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`implemented`** (step implement)

| id | owner | unit | fact |
|---|---|---|---|
| `implemented.green` | worker | task | an authentic Green per task |
| `implemented.preserves` | worker | task | a `preserves` task changed the product, the tests stand |
| `implemented.changed` | worker | task | a returned task's product files differ from what the human returned |
| `implemented.spec` | worker | - | the accepted specification stands |
| `implemented.suite` | core | - | the suite on the current tree passes; every frozen test passed; the tests the Change found stand |
| `implemented.coverage` | core | - | coverage.yaml with the evidence summary |
| `implemented.phase` | worker | - | the implement step changed only what it writes |
| `implemented.scope` | worker | - | every changed path is in a write set of this diff, or allowed |

**`converged`** (step verify)

| id | owner | unit | fact |
|---|---|---|---|
| `converged.done` | worker | - | `done` of Verify: the Worker read the Core's summary (bit) |
| `converged.drafts` | human | - | no draft capability |
| `converged.spec` | worker | - | the accepted specification stands |
| `converged.suite` | core | - | the suite on the gate's tree passes; the tests the Change found stand |
| `converged.trace` | core | - | the trace warnings are written |
| `converged.phase` | worker | - | the verify step changed only what it writes |
| `converged.scope` | worker | - | every changed path is in a write set of this diff, or allowed |
<!-- /generated -->

## Записи и свёртка

Журнал Change хранит по порядку `seq`:

| `kind` | Кто пишет | Что значит |
|---|---|---|
| `gate` | `done`; принятие человеком (`decide --spec accepted`, `--plan accepted`) | гейт записан: выполненные требования, копии declaring, манифест `tree` |
| `done` | `done` | бит шага (`step`, `unit` для среза Specify) |
| `decide` | `decide`, `return` | вердикт человека: `subject` (`request`, `routing`, `spec`, `plan`, `task:<ID>`, `decision:<DEC>`, `issue:<seq>`, `change`), `decision` (`accepted`, `returned`, `cancelled`, `dismissed`, `closed`, `rejected` у Decision), `note`, `was` (digest предмета, каким его видел человек) и `who`; `void_from: <гейт>` возврата гасит все последующие записи гейтов, биты и стоящие на них вердикты |
| `issue` | `issue` | проблема Worker (`step`, `task`, `note`, `digest`); открыта до следующего вердикта человека |
| `write`, `capability` | Artifact Writer, `capability propose` | записанные байты |
| `archive` | `done` после `converged`; `decide --close` | Change закрыт: `dest`, `reason`, перенесённые источники intake |

Свёртка читает их один раз, под проверкой цепочки: текущий гейт - первый после последнего записанного; гейт, записанный не в свою очередь, - ошибка цепочки. Какой вердикт что гасит:

| Вердикт | `void_from` |
|---|---|
| `return --to intake` | `intake` |
| `return --to analyze` | `analyzed` (вместе с принятием спеки) |
| `return --to specify` | `specified` (каждый срез специфицируется заново; Specify ждёт вердикта человека) |
| `return --to decompose` | `decomposed` |
| `return --to declare [--task <id>]` | `declared` (файлы продукта задачи - как их застал гейт; Red, взятый до возврата, не считается) |
| `return --to implement [--task <id>]` | `implemented` (Green задачи, взятый до возврата, не считается) |
| `--task <id> --status cancelled`, `--decision`, `--spec`/`--plan --status accepted`, `--dismiss` | - |
| `--close --status rejected\|duplicate\|superseded\|not-reproduced` | Change закрыт и перенесён в архив |

Состояние задачи вычисляется, а не задаётся: `cancelled` (стоящий вердикт человека), `superseded` (Red already-green у задачи с `requirement_delta: none`), `implemented` (прошедший Green, который прогнало ядро; весь набор судится по дереву на гейтах, а не по задаче), `declared` (подлинный Red), иначе `pending`. Срез специфицирован, когда стоит его бит Specify.

## Закрытие

После записи `converged` команда `done` закрывает Change: запись `archive` ложится в журнал, затем каталог переименовывается в `docs/archive/changes/<id>/` (архив прежнего ядра сохраняет имя `<date>-<id>`; номер читается из change.yaml), источники intake переносятся в `docs/archive/intake/`. Прерванный перенос оставляет запись; `next` называет Change, `done` доводит перенос. Change, который не сойдётся, закрывает человек: `deltafuse decide <change-dir> --close --status <status> --note "<почему>"` (`rejected`, `superseded` до `converged`; `duplicate` до `specified`; `not-reproduced` с доказательством).

---

## Decision State Machine

Решения в реестре `docs/decisions/DEC-NNNN-*.md` (привязаны к Change через `change: CHG-NNN` либо на уровне репозитория с `change: null`). Decision сохраняет статус: это политика репозитория, а не стадия Change.

```text
[proposed] ---> [accepted]
           ---> [rejected]
           ---> [superseded]
```

- `proposed`: черновик решения сформирован аналитиком или ИИ, содержит варианты (options) и контекст;
- `accepted`: решение принято человеком (Human Gate); последствия зеркалируются в `docs/spec/**`;
- `rejected`: решение отклонено человеком, выбран альтернативный путь или сохранён статус-кво;
- `superseded`: решение устарело и заменено более новым принятым решением.

ИИ строго запрещено переводить Decision в `accepted` или `rejected`.

---

## Фазы evidence

- `red`: таргетный тест падает на исходном коде по строго ожидаемой причине (`evidence/red/<task-id>.yaml`, обязательное поле `task: TASK-NNN`);
- `green`: таргетный тест проходит на изменённом коде (`evidence/green/<task-id>.yaml`, обязательное поле `task: TASK-NNN`);
- `suite`: прогон всего набора тестов на одном дереве кода, его делает ядро (`done` на `decomposed`, `implemented` и `converged` или `--phase suite` по запросу); падения, которые объясняют замороженные Red задач без Green, запись держит отдельно (`expected`) от остальных (`unexpected`) (`evidence/suite/<16 hex tree.code>.yaml`, без поля задачи: одна запись на дерево).

---

## Инвариант версионирования (Framework & Schema Pinning)

При создании Change в `change.yaml` фиксируются:
```yaml
schema_version: 3
framework:
  version: <framework-version>
  content_hash: sha256:...
```

`routing.yaml` и `coverage.yaml` не требуют `schema_version`; неизвестные ключи верхнего уровня там игнорируются.

Активный Change обязан завершаться в соответствии с зафиксированной версией фреймворка. Если ядро не то, что закреплено в lock, `next` останавливается (`open.pin`), а `done`, `evidence` и `new` отказывают (`decide` - нет, чтобы человек мог закрыть Change до обновления).
