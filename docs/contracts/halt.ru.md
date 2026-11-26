# Контракт halt (DeltaFuse ↔ хост)

[English](halt.md) | [**Русский**](halt.ru.md)

Машинная схема: [halt.schema.yaml](halt.schema.yaml) (контракт v2). **v2** (3.4, решение владельца 2026-11-26) против v1: `command` выбора - `^deltafuse (decide|return) ` (с 3.4 клик может вернуть Change на шаг), id выборов стабильны, у halt `spec` есть необязательное `covers`. Хост, сделанный под v1, обновляется: он запускал только `deltafuse decide …` и откажет кнопкам `return`.

**Канон продюсера** — этот репозиторий. Хост (Cursor, IDE, оркестратор) пинит ту же схему. Это не схема продукта; installer не копирует `docs/contracts/**` в продукт.

Продюсер: `deltafuse next --json` и `deltafuse done <change-dir> --json` (тот же ответ плюс `recorded`; `deltafuse.core.protocol.build_halt`). Клик: `deltafuse decide`. Ядро не рисует кнопки, не auto-accept и не делает `git push`.

`halt` — объект по этой схеме или JSON `null`. `null` — выбрано требование воркера (или работы нет): выполнить skill, кнопок нет.

## Роли

| Сторона | Где | Обязанность |
|---|---|---|
| Продюсер | Ядро DeltaFuse | Отдать валидный `halt`. Нет merge/`git push`. |
| Потребитель | Хост | Показать `choices` кнопками. Ждать. Выполнить только `choice.command`. Воркер не выбирает. |
| Воркер | LLM или человек | Пишет файлы Change. На Human Gate останавливается. |
| Склад | git продукта | Decisions, spec, Change. `decide` пишет клик. |

## Хост обязан

Кнопки — только `halt.choices[].label`. Ненулевой `command` — запустить как есть из корня продукта (`deltafuse decide …` или, с 3.4, `deltafuse return …` - человек возвращает Change на шаг с причиной); `<заполнитель>` в нём (`--note "<why>"`) - текст человека, хост спрашивает его до запуска. Id выборов стабильны: `accept-spec:<CHG>`, `return-specify`; `accept-plan:<CHG>`, `return-decompose`; у issue Worker (`blocked`, `open.issues`) - `return-declare:<task>`, `return-implement:<task>`, `return-<step>`, `cancel:<task>`, `dismiss:<seq>`, `close-rejected`. У halt `spec` есть необязательное поле `covers`: разность (раздел - `added`/`modified`/`removed`) и цитируемые разделы с digest. `id: inspect` / `command: null` — стоп, не `decide`. Ждать человека. Пак бенча (`oracle.yaml`, `hidden_suite`) не класть в песочницу воркера и не в адаптеры skills. Доска — другой репозиторий, читает [снимок](board-snapshot.ru.md). UI fuse-map и кнопки Cursor **вне** `src/deltafuse/**`. Когда `halt` - объект, `write` на том же `next --json` пуст: не открывать запись в код продукта, пока кнопки на экране ([leash.ru.md](leash.ru.md)).

## Транспорт

```text
deltafuse next <product-root> --json
deltafuse decide <change-dir> --decision DEC-0001 --status accepted --note "<ответ>"
deltafuse decide <change-dir> --spec --status accepted
deltafuse return <change-dir> --to specify --note "<почему>"
```

Stdout при `--json` — один JSON. Выход `next`: 0 - требование воркера или работы нет (`kind: done`), 1 - halt для человека (`decision`, `spec`, `plan`, `blocked`; у `blocked` в choices команды `deltafuse decide` и `deltafuse return` - дополнение, которое v1 допускает), 2 - продукт не читается. Ответ `next --json` - `schema_version: 2`. `next` не пишет продукт. `decide` — единственная запись клика Human Gate. Гейты не принимают `accepted`/`rejected` без записи `decide` человека (в `receipts.jsonl` Change; Decision без Change — в `.deltafuse/receipts/`).

## Запреты

Хост: не давать воркеру выбрать choice; не auto-accept DEC/spec/merge/push; не добавлять кнопки merge/push; не копировать pack в sandbox; не рисовать fuse-map из `docs/changes/**`. Продюсер: не отдавать command кроме `deltafuse decide …` / `deltafuse return …` / `null`; не auto-accept; не класть oracle в JSON; не рисовать UI в `src/deltafuse/**`.

Пример JSON — в [английской версии](halt.md).
