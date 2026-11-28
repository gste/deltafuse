# Подключение DeltaFuse

[English](using.md) | [**Русский**](using.ru.md)

DeltaFuse устанавливается как versioned external framework. Product repository хранит product state и тонкий integration layer, но не копию канонической process documentation.

## Install

> **DF3-005**: two supported channels — nested source checkout (`vendor/deltafuse`) or a wheel. The wheel ships the immutable runtime asset bundle (schemas, templates, skills) and needs no source checkout. Scaffold new Changes with `deltafuse new --title "<title>" --route code|docs|ops` (the Core gives the id) — it never closes Intake. Upgrades fail closed while active Changes exist; evidence stamps are never re-signed.
>
> **3.4 П6**: `deltafuse check <product-root>` после слияния судит, что закрепили закрытые Change (принятые разделы, замороженные тесты, требования, которые они сторожат, один каталог на номер), и гоняет полный набор; `init` кладёт `.github/workflows/deltafuse-check.yml` рядом с workflow leash (файл продукта: JDK и Maven JVM-продукта добавляются в нём). Существующий `deltafuse-leash.yml` не трогается: его шаг `Product tests` можно убрать, когда работает `check`.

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

`.deltafuse/config.yaml` объявляет требуемую версию framework и project settings, включая `workflow.leash`. `.deltafuse/lock.yaml` фиксирует resolved version, schema version и framework content hash, и больше ничего. Ключ, которого никто не читает, отклоняется как неизвестный: 3.4 убрал `paths`, `workflow.auto_accept_decisions`, `workflow.integrity_profile`, `workflow.call_width`, `workflow.schema_version` и `project.capability_catalog`, а `deltafuse init --force` вырезает их из существующего config (за это ручается его запись `init`). `workflow.tests` - шаблоны тестов человека; любой прогон тестов ядро собирает из них (см. Evidence ядра).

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

Свежий `init` ставит `workflow.leash: advisory`: `deltafuse done` сам запускает leash до записи каждого гейта и сообщает о записи вне envelope шага (в журнале и в stderr), не отказывая, так что проверка не зависит от того, запустил ли Worker `deltafuse leash`. `off` выключает её и hook. После `project.baseline: accepted` поставить `workflow.leash: enforce` (тогда `done` не записывает гейт, пока путь вне envelope) и перезапустить installer (`deltafuse init --force`). Тогда появится локальный git `pre-commit`, который зовёт `deltafuse leash`, даже если воркер команду не набрал, и тот же скрипт как `pre-merge-commit` — hook, который вместо него запускает чистый `git merge` (у старой установки только первый: запустить `deltafuse init` снова). Ветка, внедряющая DeltaFuse при основной ветке без него, судится от коммита, который его там поставил; не судится только этот коммит. Hook запускает интерпретатор, которым был запущен установщик (его абсолютный путь записан в hook, а hook не входит в репозиторий); `DELTAFUSE_PYTHON` его переопределяет, а `python` из PATH запускается, только если того интерпретатора уже нет; повторный `init` на другой машине перезаписывает путь. Шаблон GitHub Action (`.github/workflows/deltafuse-leash.yml`) копируется один раз и необязателен. per-ankh и fuse-map включают `enforce` сами. `advisory` — hook отрабатывает, commit не валится. `off` — hook нет; сам `deltafuse leash` при нарушениях всё равно падает.

## Evidence ядра

Воркер пишет тесты и продуктовые файлы. Тесты запускает и доказательство записывает ядро; команды тестов Воркер не пишет (3.4). Шаблоны объявляет человек в `.deltafuse/config.yaml` - это настройка человека, читается как закоммичена:

```yaml
workflow:
  tests:
    kind: maven            # maven | gradle | pytest: какой отчёт читать и как раскрыть {tests}
    suite: mvn -B test
    select: mvn -B test -Dsurefire.failIfNoSpecifiedTests=false -Dtest={tests}
    report: [target/surefire-reports]   # необязательно; по умолчанию - где kind оставляет XML
    timeout: 900           # необязательно, секунды
    check: python {script} # маршруты docs/ops: файл проверки, который пишет Воркер
```

`init` пишет их новому продукту по его сборке (`pom.xml`, сборка Gradle, иначе pytest). `{tests}` заполняет ядро: Maven `Class#a+b,Other`, Gradle пары `--tests X`, pytest id узлов; вложенный класс выбирается классом верхнего уровня, больше 50 тестов - классами или файлами. Ядро добавляет только опции отчёта: pytest `--junitxml=<файл>`, `--tb=long`, `-p no:cacheprovider` (и убирает `PYTEST_ADDOPTS`, `PYTEST_PLUGINS`); Maven `-DtrimStackTrace=false`.

```text
deltafuse evidence <change-dir> --phase red --task TASK-001     # тесты задачи, написанные после Decompose
deltafuse evidence <change-dir> --phase green --task TASK-001   # тесты, замороженные Red, отдельно
deltafuse evidence <change-dir> --phase suite                   # весь набор на текущем дереве, по просьбе
```

Ядро читает JUnit XML раннера по каждому тесту. Red - невыполненное утверждение или исключение, верхний кадр проекта которого в коде продукта (заглушка, которая бросает). Исключение в коде теста или его помощника, исключение без кадров проекта, тест, который не запустился или отсутствует, - отказ Red с типом, сообщением и `путь:строка`. Green принят, если все замороженные тесты прошли в этом прогоне и с Red изменился не тестовый файл из `allowed_paths` задачи. Весь набор гоняется один раз на дерево кода (`evidence/suite/<16 hex tree.code>.yaml`): `done` запускает его базовым на `decomposed` (красная база - остановка для человека) и перед `implemented`; замороженные Red-тесты задач без Green в нём ожидаемы - и другого живого Change в том же дереве (их судят его гейты, не гейты этого Change). Таймауты: `workflow.tests.timeout`, иначе 1 800 с для базы и `max(120, 3 x её длительность)` после. Команда после `--` - отказ (код 2), ничего не запускается. Ядро ставит штамп на YAML; гейт `declared` (`declared.red`) отвергает schema-valid файл, который написали не через `deltafuse evidence`.

## Coverage ядра

После routing и одного среза на primary capability Ядро само пишет матрицу claims, когда `done` записывает гейт `analyzed` (и снова на `implemented` и `converged`, со сводкой evidence). Воркер не пишет `coverage.yaml`; отдельной команды coverage нет.

## Specify по одному срезу

После Analyze `deltafuse next` называет один срез для Specify (`specified.slice`). Пишите только его `spec_refs`. Не загружайте всё дерево `docs/spec/**`. Когда срез написан, `deltafuse done` записывает его Specify; когда записаны все срезы и delta проходит машинные проверки, `next` останавливается на вердикте человека. Гейт `specified` принадлежит человеку: его принятие записывает гейт.

## Следующая работа

Change id не обязателен. Ядро называет одно требование - первое невыполненное, Worker раньше человека, - а Worker заканчивает работу командой `done`:

```text
deltafuse next
deltafuse next --json
deltafuse next <change-dir> --explain
deltafuse done <change-dir>
deltafuse issue <change-dir> [--task TASK-001] --note "<что не так>"   # проблема Worker - человеку
deltafuse decide <change-dir> --decision DEC-0001 --status accepted --note "<ответ>"
deltafuse decide <change-dir> --spec --status accepted
deltafuse return <change-dir> --to specify --note "<почему>"            # человек возвращает Change на шаг
deltafuse decide <change-dir> --dismiss <seq> --note "<почему>"         # человек отклоняет issue Worker
deltafuse decide <change-dir> --close --status rejected --note "<почему>"
```

`next --json` (schema 2) называет Change, гейт, шаг, skill, `requirement` (`id`, `owner`, `unit`), `instruction`, `errors`, `read`/`write` и `do` - команды, последняя из них `deltafuse done <change-dir>`, - а для требования, по которому ядро гоняет тесты, `run` (`template`, `command`, `tests`, `timeout`): что запустит `deltafuse evidence` или следующий `done` (требование `core`, весь набор, запускает сам `done`). Выход 0 - требование Worker или работы нет, 1 - halt для человека, 2 - продукт не читается. `--human` печатает тот же ответ текстом для человека-воркера; `--explain` показывает все гейты Change с ответом каждого требования, только чтение. `done` записывает бит шага, когда его требование - первое невыполненное, затем каждый гейт, все требования которого выполнены; отвечает как `next` плюс `recorded`; выход 0 - что-то записано или работа Worker впереди, 1 - остановился на ошибках или на человеке, 2 - Change не сдвинуть. `deltafuse decide` - единственный писатель вердиктов человека; правка frontmatter ничего не закрывает. `--spec --status accepted` принимается, только когда спецификация - первое, что осталось (все срезы специфицированы, delta прошла машинные проверки); `--status rejected` не блокируется никогда - он гасит `specified` и дальше, каждый срез специфицируется заново. Принятие относится к тексту цитируемых требований: если его править после, гейты отказывают, пока текст не вернут или не примут заново. `--close --status rejected|duplicate|superseded|not-reproduced --note "<почему>"` закрывает Change без сходимости и переносит его в архив (docs/state-machine.ru.md).

**Пароль Human Gate (опционально).** `next --json` говорит, как отвечать: `halt.human_check` равен `none` (кнопки в чате) или `password` (`halt.terminal_required`: в prompt перечислены команды, которые человек запускает в терминале); отказавший из-за отсутствия терминала `decide` печатает команду для ввода. `deltafuse gate-password set` хранит солёный хэш PBKDF2 в `.deltafuse/gate-password.yaml` (файл ядра: leash отвергает его в diff воркера). После этого `decide` спрашивает пароль в терминале до любой записи и отказывает, если stdin — не терминал; флага или переменной окружения для пароля нет. Каждый receipt пишет `human_check: password` или `none`. `gate-password clear` и смена требуют текущий пароль; `gate-password status` показывает, включён ли он. Пароль закрывает команду `decide`, а не журнал: от модели, подделывающей файлы руками, защищает изоляция воркера на хосте.

Точка входа LLM по умолчанию — `/run` (сквозной режим): `deltafuse next`, загрузить skill, выполнить instruction, `deltafuse done`, продолжить в той же сессии. Не ждать вставленных `/analyze` … `/verify`. Когда `next --json` даёт `halt` вида `decision`, `spec` или `blocked`, показать `halt.choices` кнопками хоста по [контракту halt](./contracts/halt.ru.md), ждать, выполнить только `choice.command`. `inspect` (`command: null`) — стоп. Одношаговые skills — чтобы после сбоя перезапустить один шаг.

Сгенерированные skills привязывают воркера к LLM на один шаг: в них суждение шага и запись файлов Change. Протокол - `next`, instruction, `done` - записан один раз, в `/run`. Следующую слеш-команду сами не выбирают.

Halt для человека - выход 1 и `halt.choices`; если работы нет и нового intake нет - выход 0 и halt `done`.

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

`deltafuse next --json` `write` — список путей, куда воркер может писать ([leash.ru.md](./contracts/leash.ru.md)). Хост MUST резать write-tools по нему. Если не умеет — `/run` всё равно зовёт `deltafuse leash` перед концом шага (не замена hook). `deltafuse leash` сверяет git-дифф (или `--file`) с готовыми envelope. Intake не пишет `src/**`. Leash судит каждый неисключённый путь, а не только `src/**` и `tests/**`: нет открытого шага плюс любой грязный файл продукта (в том числе `pom.xml`, `README.md`, `.gitignore`, workflow CI) — orphan, команда падает. Чтобы Change мог писать файл вне корней кода, человек называет его в `workflow.code_roots` (`[src/**, tests/**, pom.xml]`), а задача — в `allowed_paths`. Config без `workflow.leash` читается как `enforce` везде. Корень продукта — корень его git-репозитория (или git нет): в подкаталоге репозитория `init` и `leash` отказывают. Hook не клонируется: на свежем клоне `deltafuse leash` и `validate-layout` предупреждают, что hook не запускает leash; ставит его `deltafuse init <product-root>`. `init.ps1` разрешает относительный путь от текущего каталога PowerShell; при сомнении передавайте абсолютный. `--file` принимает путь как набран (абсолютный, с `..`) и отказывает пути вне продукта. Первый коммит репозитория hook пропускает. Когда `next` остановился на человеке, `write` пуст, запись в код продукта выключена. `docs/spec/**` — orphan только после `project.baseline: accepted`. `docs/intake/**`, `docs/archive/**`, `.deltafuse/**` и `AGENTS.md` не orphan. `workflow.leash: advisory` — те же нарушения, exit 0. `enforce` ставит git hook и (по желанию) CI; `off` — нет. Чтобы прочитать дифф, нужен git-репозиторий хотя бы с одним коммитом: свежий продукт без коммита получает exit 2 и сообщение сделать первый коммит (`--file` дифф пропускает). UI fuse-map и кнопки Cursor живут вне `src/deltafuse/**`.

```text
deltafuse leash <product-root>
deltafuse leash <product-root> --file src/foo.py
```

## Artifact Writer

Ядро предоставляет управляемую схемам службу сериализации и валидации для артефактов пакетов Change ([artifact-writer.ru.md](./contracts/artifact-writer.ru.md)).

`artifact write` — единственная команда Writer: прежние подкоманды `describe`, `create`, `update`,
`validate` и `update-index` удалены в 3.3.9 - ни один навык ими не пользовался. С 3.4 индекса файлов
Change в `change.yaml` нет.

**Путь воркера — `artifact write`** (3.4 П10). Воркер пишет структуру только через Writer: прозу (тело) и поля, которые называет форма вида, а `id`, `change`, `claims` среза, сам файл и одну запись `write` пишет ядро: `deltafuse artifact write --kind task --change docs/changes/CHG-101 --input task.json`, где `task.json` — `{"identity": "TASK-001", "fields": {...}, "body": "проза"}`; `next --json` выдаёт его как `form` требования - известное ядру заполнено, допустимые значения перечислены. Файла нет — создаётся; есть — присланные поля заменяют прежние. Та же запись дважды - no-op; отказ (exit 1) - та же форма с ошибками по полям. Запись `spec-delta` называет срез и заменяет только его раздел прозы. Хост с вызовом функций отдаёт тот же вход как типизированный инструмент. Виды: `change`, `request`, `routing`, `slice`, `spec-delta`, `task`, `decision` - каждый определён один раз в `src/deltafuse/core/model.py` вместе с шагом, до которого пишется (docs/contracts/artifact-writer.ru.md). Файл вида, байты которого не те, что называет его последняя запись, правили руками: leash его отвергает, гейты (`open.package`) его называют.

### Ручное создание и существующие артефакты
Существующие артефакты никогда автоматически не перезаписываются и не мигрируют массово; Writer читает файлы, созданные вручную. Новые записи `routing.yaml`, `spec-delta.md`, слайсов и задач идут через Writer: leash судит только то, что изменилось с его базы, поэтому уже закоммиченные артефакты не затронуты.

### Процедура восстановления транзакций
Операция Writer (`artifact write`) — один файл и одна запись `write` в `receipts.jsonl` Change (3.4 П10). Запись, прерванную между ними, завершает та же запись снова: байты уже на месте, добавляется только запись журнала. Файл, за байты которого не ручается ни одна запись, правили руками; тогда Writer принимает только запись вида целиком.



## Внешние доски

Read-only UI (fuse-map) обязан читать [контракт снимка доски](./contracts/board-snapshot.ru.md) и для карточек, и для колонок/шагов (`layout`). Нельзя разбирать `docs/changes/**` и хардкодить lifecycle. Installer не копирует `docs/contracts/**` в продукт. fuse-map пинит `schema_version` у себя. Этот репозиторий UI доски не содержит.

```text
deltafuse board <product-root> --json
deltafuse board <product-root> --json --archive
```

Stdout — один JSON. Файлы продукта не пишутся. Нет `.deltafuse/lock.yaml` — ошибка, не пустая доска.




## Восстановление

- Запись гейта - единственная запись акта, полузаписанного не остаётся; прерванное закрытие (запись есть, переноса нет) доводит `deltafuse done <change-dir>`.
- Ни Change, ни задача, ни срез не хранят статус: `status`, записанный руками, - ошибка схемы и ничего не двигает. Ручные правки не мигрируются.
- Артефакты неподдерживаемых версий схем останавливаются с диагностикой `schema_version` и остаются нетронутыми; мигрируйте вручную на v3.
- Версионирование артефактов (V3-FIX-013): `change` и каталог capabilities несут явный `schema_version: 3`, `evidence` — `schema_version: 4` (3.4: прогоны ядра; только схема 4). Вложенные в Change артефакты (`tasks/**`, `slices/**`, `decisions/**`, frontmatter `spec-delta`, `routing.yaml`, `coverage.yaml`) наследуют версию родительского Change — собственного `schema_version` у них нет, и они валидируются fail-closed через контракт Change.
- Проверяйте весь продуктовый контракт в любой момент: `deltafuse validate-config .`.
- Записи ядра о Change лежат в самом Change: `docs/changes/<dir>/receipts.jsonl` (каждый гейт, `done` шага, запись Writer, `decide` и архив, связанные `seq`/`prev`/`digest`), `manifests/` (манифесты кода, спецификации и Change, на которые ссылаются записи) и `snapshots/` (копии гейта declaring); они уезжают в архив вместе с Change, поэтому две ветки с Change в каждой сливаются без конфликта. Вердикт по Decision без Change, допуск человека и `init` — отдельные файлы в `.deltafuse/receipts/` (их коммитят; `git add -f`, где `.deltafuse/` исключён). Запись, потерянная или изменённая неудачным слиянием или рукой, останавливает Change с `seq` этой записи; журнал восстанавливают из системы контроля версий. Профиль `broker-signed` удалён (его ключ лежал в репозитории); используйте пароль Human Gate.
- Переход продукта 3.3 — один hard switch: `deltafuse init <product-root> --force` (нет активных Change, нет открытых транзакций Writer) переносит `.deltafuse/transitions.jsonl`, `gate-journal.jsonl`, `journal-head`, `receipts/tx-*.json` Writer и `snapshots/` байт в байт в `docs/archive/legacy-3.3/` и пишет запись `init` о том, что дописал и перенёс, с тем, что там застал (`was`); коммит обновления проходит hook по этой записи, без `--no-verify`. Правка настроек человека, лежавшая на диске до обновления, — не её: её допускает человек (`deltafuse decide <product-root> --allow .deltafuse/config.yaml`), до или после `init --force`. До этого ядро 3.4 отказывает продукту, называя эту команду. Архивные Change 3.3 остаются как есть: история без собственного журнала.
