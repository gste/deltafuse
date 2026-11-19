# Подключение DeltaFuse

[English](using.md) | [**Русский**](using.ru.md)

DeltaFuse устанавливается как versioned external framework. Product repository хранит product state и тонкий integration layer, но не копию канонической process documentation.

## Install

> **DF3-005**: two supported channels — nested source checkout (`vendor/deltafuse`) or a wheel. The wheel ships the immutable runtime asset bundle (schemas, templates, skills) and needs no source checkout. Scaffold new Changes with `deltafuse new <change-id> --route code|docs|ops` — it never closes Intake. Upgrades fail closed while active Changes exist; evidence stamps are never re-signed.

Из доверенного DeltaFuse checkout или package:

```powershell
./scripts/init.ps1 -TargetDir C:\path\to\product
```

```bash
bash ./scripts/init.sh /path/to/product
```

Installer создаёт без перезаписи существующих product files по умолчанию:

```text
.deltafuse/config.yaml
.deltafuse/lock.yaml
docs/intake/
docs/changes/
docs/spec/
docs/decisions/
docs/archive/intake/
docs/archive/changes/
```

Также ставит adapter skills в `.agents/skills/`, `.cursor/skills/` и `.gemini/skills/`. `adapters.mode`: `auto` (по умолчанию), `link` или `copy`.

### Host instructions

`AGENTS.md` и `AGENTS.override.md` — необязательная integration surface, которой владеет host. По умолчанию DeltaFuse не создаёт и не меняет ни один из них. В интерактивном terminal `init` спрашивает способ интеграции; в CI/non-interactive режиме оба файла сохраняются, а явная активация выполняется через `/run` или `deltafuse next --json`. Детерминированный выбор: `--agents-md=bridge|preserve|replace`. `bridge` добавляет один короткий размеченный bridge в effective file (`AGENTS.override.md` имеет приоритет); `replace` заменяет существующий effective file и в интерактивном режиме требует второго подтверждения. Полный Worker contract остаётся в generated `run` и lifecycle skills.

- **link**, если checkout фреймворка лежит внутри продукта (git submodule или vendor path, рекомендуется `vendor/deltafuse`): каждый скилл — относительный symlink на `process/skills/<name>`. Cursor видит живые скиллы после `git submodule update`. `init --force` только обновляет `.deltafuse/lock.yaml`. Сами ссылки в git не коммитить. На Windows без права на symlink installer может сделать directory junction (абсолютный, только локально).
- **copy** в остальных случаях и если ОС отказывает в symlink: stamped snapshots с `DO NOT EDIT`, version, source URI и content hash.

Installer не создаёт `docs/process/`, `docs/init/` или `docs/todo/` внутри product repository.

## Pinning and upgrades

Всё, чем владеет Ядро, пишется `deltafuse` без дефиса: CLI, Python-пакет, пин продукта `.deltafuse/` и git slug (`gste/deltafuse`). Nested checkout класть в `vendor/deltafuse`, чтобы путь clone и `source` в `lock.yaml` совпадали. Сабмодуль не класть в `.deltafuse/` — это каталог пина, не checkout.

```bash
git submodule add https://github.com/gste/deltafuse.git vendor/deltafuse
```

`.deltafuse/config.yaml` объявляет требуемую версию framework и project settings, включая `workflow.leash` и `workflow.auto_accept_decisions`. `.deltafuse/lock.yaml` фиксирует resolved version, schema version, framework content hash и `auto_accept_decisions`. После смены `auto_accept_decisions` перезапустите инсталлятор, чтобы lock совпал с config. `workflow.evidence_timeout` - сколько секунд `deltafuse evidence` даёт тестовой команде (по умолчанию 90; сборке Maven или Gradle, которая сначала компилирует модуль, нужно больше); `--timeout` переопределяет его для одного вызова. (`workflow.call_width` убран в 3.3.6; старый config или lock с ним принимается и игнорируется.)

Framework content hash - идентичность содержимого: текстовые файлы хешируются с CRLF, прочитанным как LF, поэтому CRLF- и LF-checkout одного фреймворка дают один хеш.

Для framework release файл `VERSION` является единственным machine-readable источником версии. Package metadata читает его динамически, а installer templates содержат schema-valid marker `0.0.0`, который каждый installer заменяет значением из `VERSION`. Поэтому version bump меняет `VERSION` и человекочитаемую release-запись в `CHANGELOG.md`; generated assets синхронизируются без встраивания номера релиза.

Повторный запуск installer с `-Force` (PowerShell) или `--force` (Bash) является явным framework upgrade. Он обновляет requested version в config и lock. Linked adapters следуют за nested checkout; copied adapters перегенерируются. Product-owned specification, Changes, Decisions, host instruction files и существующие templates сохраняются. До изменения lock:

1. Проверить active Changes и записанные в них framework/schema versions.
2. Завершить их на прежней версии либо закрыть решением человека: `deltafuse decide <change-dir> --close --status rejected|superseded --note "<почему>"` работает из любого статуса до `converged`, в том числе когда ядро уже не совпадает с lock.
3. Перезапустить installer и проверить product layout.

Нельзя вручную править adapter skills (копии или канонические файлы, на которые они ссылаются) и создавать локальный process fork. Product-specific routing и repository conventions находятся в `.deltafuse/config.yaml` и, если host выбрал его, собственном тонком `AGENTS.md`.

## First operation

| Product state | Operation |
|---|---|
| Нет accepted specification baseline | Установить `project.baseline: draft`, выполнить `/intake`, затем Bootstrap через Analyze и Specify |
| Accepted specification существует | Установить `project.baseline: accepted`, создавать Changes через `/intake` |

Initial capability catalog предлагается ИИ и принимается человеком. После acceptance изменения capabilities требуют explicit catalog deltas.

Свежий `init` ставит `workflow.leash: advisory`: `deltafuse advance` сам запускает leash до записи каждой квитанции и сообщает о записи вне envelope шага (в журнале и в stderr), не отказывая, так что проверка не зависит от того, запустил ли Worker `deltafuse leash`. `off` выключает её и hook. После `project.baseline: accepted` поставить `workflow.leash: enforce` (тогда `advance` отказывает, пока путь вне envelope) и перезапустить installer (`deltafuse init --force`). Тогда появится локальный git `pre-commit`, который зовёт `deltafuse leash`, даже если воркер команду не набрал. Hook запускает интерпретатор, которым был запущен установщик (его абсолютный путь записан в hook, а hook не входит в репозиторий); `DELTAFUSE_PYTHON` его переопределяет, а `python` из PATH запускается, только если того интерпретатора уже нет; повторный `init` на другой машине перезаписывает путь. Шаблон GitHub Action (`.github/workflows/deltafuse-leash.yml`) копируется один раз и необязателен. per-ankh и fuse-map включают `enforce` сами. `advisory` — hook отрабатывает, commit не валится. `off` — hook нет; сам `deltafuse leash` при нарушениях всё равно падает.

## Evidence ядра

Воркер пишет тесты и продуктовые файлы. Ядро записывает доказательство:

```text
deltafuse evidence <change-dir> --phase red --task TASK-001 --changed-path tests/test_foo.py -- pytest tests/test_foo.py -q
```

Import/syntax и Red с `_` не authentic. Ядро ставит штамп на YAML; гейт `declaring` (`advance` или read-only `check-gate`) отвергает schema-valid файл, который написали не через `deltafuse evidence`.

## Coverage ядра

После routing и одного среза на primary capability Ядро пишет матрицу claims. Воркер не hand-write `coverage.yaml`:

```text
deltafuse coverage <change-dir>
```

Затем `deltafuse advance <change-dir> --gate analyzed`. Повтор сохраняет уже записанные `tasks` / `evidence` / `status`.

## Specify по одному срезу

После Analyze `deltafuse next --step specify` называет один неспецифицированный срез. Пишите только его `spec_refs`. Не загружайте всё дерево `docs/spec/**`. Когда все срезы `specified`, `specify_pass` = `close`: предложите спецификацию командой `deltafuse state <change-dir> --change --status specification-proposed`, затем запустите `deltafuse next`. Не предлагайте на середине набора. Гейт `specified` принадлежит человеку: его вердикт применяет гейт, поэтому Worker в Specify никогда не запускает `advance`.

## Следующая работа

Change id не обязателен: Ядро берёт первый ready элемент.

```text
deltafuse next
deltafuse next --list
deltafuse next --human
deltafuse next --step declare --json
deltafuse decide <change-dir> --decision DEC-0001 --status accepted
deltafuse decide <change-dir> --spec --status accepted
deltafuse decide <change-dir> --close --status rejected --note "<почему>"
```

`--human` — тот же шаг для человеческого воркера: glob чтения/записи, `evidence` где нужно, затем `deltafuse advance --gate <gate>`. Не второй процесс. `deltafuse decide` — единственный писатель `accepted`/`rejected` у DEC и spec; правка frontmatter гейт не закрывает. `--spec --status accepted` требует статуса Change `specification-proposed`: именно propose прогоняет машинные проверки spec-delta, поэтому `decide` отказывает в принятии, которого воркер не предложил, и ничего не записывает — сообщение называет ошибки, из-за которых proposal был бы отвергнут. `--status rejected` не блокируется никогда: человек всегда может сказать «нет» — а для уже принятой спецификации это возвращает Change на `analyzed`, чтобы предложить её заново или закрыть Change. Принятие относится к тексту цитируемых требований: если его править после, гейты отказывают, пока текст не вернут или не примут заново. `--close --status rejected|duplicate|superseded|not-reproduced --note "<почему>"` закрывает Change без сходимости; других писателей этих статусов нет (docs/state-machine.ru.md).

**Пароль Human Gate (опционально).** `next --json` говорит, как отвечать: `halt.human_check` равен `none` (кнопки в чате) или `password` (`halt.terminal_required`: в prompt перечислены команды, которые человек запускает в терминале); отказавший из-за отсутствия терминала `decide` печатает команду для ввода. `deltafuse gate-password set` хранит солёный хэш PBKDF2 в `.deltafuse/gate-password.yaml` (файл ядра: leash отвергает его в diff воркера). После этого `decide` спрашивает пароль в терминале до любой записи и отказывает, если stdin — не терминал; флага или переменной окружения для пароля нет. Каждый receipt пишет `human_check: password` или `none`. `gate-password clear` и смена требуют текущий пароль; `gate-password status` показывает, включён ли он. Пароль закрывает команду `decide`, а не журнал: от модели, подделывающей файлы руками, защищает изоляция воркера на хосте.

Точка входа LLM по умолчанию — `/run` (сквозной режим): `deltafuse next`, загрузить skill, продолжить в той же сессии. Не ждать вставленных `/analyze` … `/verify`. Когда `next --json` даёт `halt.kind` `decision` или `spec`, показать `halt.choices` кнопками хоста по [контракту halt](./contracts/halt.ru.md), ждать, выполнить только `choice.command`. `inspect` (`command: null`) — стоп. Одношаговые skills — чтобы после сбоя перезапустить один шаг.

Сгенерированные skills привязывают воркера к LLM: пишут файлы Change, закрывают гейт через `deltafuse advance <change-dir> --gate <gate>` (Ядро проверяет и ставит штамп одним вызовом; `check-gate` — read-only предпросмотр), затем `deltafuse next` в этой же сессии. Следующую слеш-команду сами не выбирают.

Пустая очередь — ненулевой exit, в выводе blocked (DEC, spec gate) и `halt.choices`, либо halt `done`, если нового intake нет.

## Бенчмарк воркера

Ставится песочница продукта, любой воркер заполняет дерево, **судья** считает диск с `--pack`. Модель из CLI не вызывается. Воркер не запускает `deltafuse-bench score`. Попытки — из журнала ядра, не из самоотчёта воркера.

```text
deltafuse-bench init M02-policy-stats <product-dir>
deltafuse-bench score <product-dir> --pack <deltafuse-bench-checkout-or-case-dir> --json --label cursor+opus-5 --out-file ../scores/opus.json
deltafuse-bench compare ../scores/opus.json ../scores/flash.json
```

См. [bench.ru.md](./bench.ru.md). Пакет — checkout deltafuse-bench или каталог кейса; оракул и hidden-тесты остаются в пакете deltafuse-bench.

## Halt хоста

`deltafuse next --json` `halt` — контракт кнопок хоста ([halt.ru.md](./contracts/halt.ru.md)). Показать каждый `choices[].label`. Выполнить только `choice.command` из корня продукта. `inspect` (`command: null`) — стоп. Не добавлять кнопки merge / `git push`. Ядро UI не рисует.

## Конверт записи

`deltafuse next --json` `envelope` — список путей, куда воркер может писать ([leash.ru.md](./contracts/leash.ru.md)). Хост MUST резать write-tools по `envelope.write`. Если не умеет — `/run` всё равно зовёт `deltafuse leash` перед концом шага (не замена hook). `deltafuse leash` сверяет git-дифф (или `--file`) с готовыми envelope. Intake не пишет `src/**`. Leash судит каждый неисключённый путь, а не только `src/**` и `tests/**`: `envelope: null` плюс любой грязный файл продукта (в том числе `pom.xml`, `README.md`, `.gitignore`, workflow CI) — orphan, команда падает. Чтобы Change мог писать файл вне корней кода, человек называет его в `workflow.code_roots` (`[src/**, tests/**, pom.xml]`), а задача — в `allowed_paths`. Config без `workflow.leash` читается как `enforce` везде. Корень продукта — корень его git-репозитория (или git нет): в подкаталоге репозитория `init` и `leash` отказывают. Hook не клонируется: на свежем клоне `deltafuse leash` и `validate-layout` предупреждают, что hook не запускает leash; ставит его `deltafuse init <product-root>`. `init.ps1` разрешает относительный путь от текущего каталога PowerShell; при сомнении передавайте абсолютный. `--file` принимает путь как набран (абсолютный, с `..`) и отказывает пути вне продукта. Первый коммит репозитория hook пропускает. При `halt.kind` `decision` или `spec` envelope пустой, запись в код продукта выключена. `docs/spec/**` — orphan только после `project.baseline: accepted`. `docs/intake/**`, `docs/archive/**`, `.deltafuse/**` и `AGENTS.md` не orphan. `workflow.leash: advisory` — те же нарушения, exit 0. `enforce` ставит git hook и (по желанию) CI; `off` — нет. Чтобы прочитать дифф, нужен git-репозиторий хотя бы с одним коммитом: свежий продукт без коммита получает exit 2 и сообщение сделать первый коммит (`--file` дифф пропускает). UI fuse-map и кнопки Cursor живут вне `src/deltafuse/**`.

```text
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py
```

## Artifact Writer

Ядро предоставляет управляемую схемам службу сериализации и валидации для артефактов пакетов Change ([artifact-writer.ru.md](./contracts/artifact-writer.ru.md)).

`artifact write` — единственная команда Writer: прежние подкоманды `describe`, `create`, `update`,
`validate` и `update-index` удалены в 3.3.9 - ни один навык ими не пользовался, а `write` сам
создаёт или обновляет и ведёт индекс в `change.yaml`.

**Путь воркера — `artifact write`** (п. 1 роадмапа). Воркер пишет структуру только через Writer: прозу (тело) и поля, а `id`, `change`, `status`, `context_budget` задачи, сам файл и индекс в `change.yaml` пишет ядро: `deltafuse artifact write --kind task --change docs/changes/CHG-101 --input task.json`, где `task.json` — `{"identity": "TASK-001", "fields": {...}, "body": "проза"}`. Файла нет — создаётся; есть — меняются только названные поля, ожидаемый sha256 ядро берёт само. Списки `spec-delta` сливаются по слайсам, проза дописывается. Хост с вызовом функций отдаёт тот же вход как типизированный инструмент. Виды: `task`, `slice`, `routing`, `spec-delta`, `change`. Leash отвергает `routing.yaml`, `spec-delta.md`, слайс или задачу, байты которых не породили ни Writer, ни ядро (`deltafuse state`, `decide`).

### Ручное создание и существующие артефакты
Существующие артефакты никогда автоматически не перезаписываются и не мигрируют массово; Writer читает файлы, созданные вручную. Новые записи `routing.yaml`, `spec-delta.md`, слайсов и задач идут через Writer: leash судит только то, что изменилось с его базы, поэтому уже закоммиченные артефакты не затронуты.

### Явное подтверждение каноникализации
Неканоничные метаданные существующего артефакта без явного согласия не переформатируются: служебный API (`ArtifactService.update`) принимает `canonicalize_metadata` вместе с ожидаемым хэшем файла. У CLI такого параметра нет.

### Процедура восстановления транзакций
Каждая операция Writer (`artifact write`) сначала, под блокировкой `ProductMutationLock`, доводит то, что прерванная оставила в `.deltafuse/journal/`, по байтам целевого файла: если в нём уже ожидаемый результат, пишется receipt и транзакция становится `committed`; если прежние байты - транзакция `cancelled` (файл так и не заменён); иначе - например, после сбоя файл правили руками - она помечается `ambiguous_stopped` и остаётся человеку. Повреждённая запись журнала останавливает запись.



## Внешние доски

Read-only UI (fuse-map) обязан читать [контракт снимка доски](./contracts/board-snapshot.ru.md) и для карточек, и для колонок/шагов (`layout`). Нельзя разбирать `docs/changes/**` и хардкодить lifecycle. Installer не копирует `docs/contracts/**` в продукт. fuse-map пинит `schema_version` у себя. Этот репозиторий UI доски не содержит.

```text
deltafuse board <product-root> --json
deltafuse board <product-root> --json --archive
```

Stdout — один JSON. Файлы продукта не пишутся. Нет `.deltafuse/lock.yaml` — ошибка, не пустая доска.




## Восстановление

- Change завис между валидацией и переходом: повторите `deltafuse advance <change> --gate <gate>` — последний receipt авторитетен, незавершённая запись статуса будет завершена.
- Статус, расходящийся с последним receipt, останавливает очередь: закройте или мигрируйте Change, либо верните артефакт в Core через `advance`. Ручные правки не мигрируются.
- Артефакты неподдерживаемых версий схем останавливаются с диагностикой `schema_version` и остаются нетронутыми; мигрируйте вручную на v3.
- Версионирование артефактов (V3-FIX-013): `change`, `evidence` и каталог capabilities несут явный `schema_version: 3`. Вложенные в Change артефакты (`tasks/**`, `slices/**`, `decisions/**`, frontmatter `spec-delta`, `routing.yaml`, `coverage.yaml`) наследуют версию родительского Change — собственного `schema_version` у них нет, и они валидируются fail-closed через контракт Change.
- Проверяйте весь продуктовый контракт в любой момент: `deltafuse validate-config .`.
- Записи ядра о Change лежат в самом Change: `docs/changes/<dir>/receipts.jsonl` (каждый `advance`, `state`, запись Writer, `decide` и `archive`, связанные `seq`/`prev`/`digest`), `manifests/` (манифесты кода, спецификации и Change, на которые ссылаются записи) и `snapshots/` (копии гейта declaring); они уезжают в архив вместе с Change, поэтому две ветки с Change в каждой сливаются без конфликта. Вердикт по Decision без Change, допуск человека и `init` — отдельные файлы в `.deltafuse/receipts/` (их коммитят; `git add -f`, где `.deltafuse/` исключён). Запись, потерянная или изменённая неудачным слиянием или рукой, останавливает Change с `seq` этой записи; журнал восстанавливают из системы контроля версий. Профиль `broker-signed` удалён (его ключ лежал в репозитории); используйте пароль Human Gate.
- Переход продукта 3.3 — один hard switch: `deltafuse init <product-root> --force` (нет активных Change, нет открытых транзакций Writer) переносит `.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`, `receipts/tx-*.json` Writer и `snapshots/` байт в байт в `docs/archive/legacy-3.3/` и пишет запись `init` о том, что дописал и перенёс; коммит обновления проходит hook по этой записи, без `--no-verify`. До этого ядро 3.4 отказывает продукту, называя эту команду. Архивные Change 3.3 остаются как есть: история без собственного журнала.
