# Стратегия и архитектура тестирования DeltaFuse 2.0

> **Цель**: Модульный, детерминированный, кроссплатформенный комплекс тестов и инструментов верификации на базе **Python 3.10+ / pytest**, исключающий платформозависимые скрипты, обеспечивающий 100% контроль инвариантов спецификаций и служащий быстрым feedback-loop валидатором для инженеров и LLM-агентов.

---

## 1. Архитектурная пирамида тестирования

```text
                     ┌───────────────────────────────┐
                     │         Worker bench          │  <- Оценка воркера с диска
                     │     (init / score / compare)  │     без LLM; pack у судьи
                     ├───────────────────────────────┤
                     │     E2E Synthetic Flows       │  <- Полный цикл Intake -> Converged -> Archive
                     │    (Deterministic Replays)    │     на синтетических фикстурах без внешних API
                     ├───────────────────────────────┤
                     │    Workflow & State Machine   │  <- FSM, гейты, DAG зависимостей,
                     │       (Process Invariants)    │     мутационные тесты T1-T8, N10, хэш-локи
                     ├───────────────────────────────┤
                     │   Schema, Layout & Contracts  │  <- Валидация 10 схем JSON Schema 2020-12,
                     │      (Structural Invariants)  │     frontmatter, шаблоны, раскладка продукта
                     └───────────────────────────────┘
```

---

## 2. Структура тестового комплекса и инструментов

Комплекс объединяет движок верификации (`src/deltafuse/`) и многоуровневый тестовый набор (`tests/`):

```text
deltafuse/
├── src/deltafuse/                    # Ядро фреймворка, валидаторы и CLI
│   ├── __init__.py
│   ├── cli.py                        # CLI: init, new, validate-layout, validate-config, evidence, next, done, decide, board, leash, artifact write
│   ├── bench/
│   │   └── journal.py                # Журнал команд продукта (его читает deltafuse-bench); init/score/compare — в deltafuse-bench
│   └── core/
│   │   ├── archiver.py               # Неизменяемый архив: перемещение Change, проверка converged, защита от перезаписи
│   │   ├── board.py                  # Read-only снимок доски для fuse-map (FM-001)
│   │   ├── context.py                # Token count (/tokenize or the A04-01 byte estimate) and context linter
│   │   ├── evidence.py               # Прогон команды продукта и запись evidence YAML (без LLM)
│   │   ├── queue.py                  # Производная очередь ready/blocked и deltafuse next
│   │   ├── steps.py                  # Машинный контракт семи шагов (skill, gate, PHASE_CONTRACTS)
│   │   ├── frontmatter.py            # Парсер Markdown + YAML frontmatter (strict extraction)
│   │   ├── fsm.py                    # Движок состояний (18 статусов), таблица переходов и валидация гейтов
│   │   ├── graph.py                  # DAG анализатор задач: топологическая сортировка и поиск циклов
│   │   ├── hasher.py                 # Вычисление sha256 framework content hash (исключение .git, __pycache__)
│   │   ├── installer.py              # Кроссплатформенная установка, генерация адаптеров (.agents, .cursor, .gemini)
│   │   ├── integrity.py              # Ссылочная целостность: якоря #REQ-*, #SC-*, решения #DEC-*, claims CR-* / O1/E1
│   │   ├── layout.py                 # Валидатор эталонной раскладки продукта, lock-файлов и маркеров DO-NOT-EDIT
│   │   └── schemas.py                # Загрузчик и валидатор 10 схем JSON Schema Draft 2020-12
├── tests/
│   ├── conftest.py                   # Общие pytest фикстуры (repo_root)
│   ├── fixtures/
│   │   └── change_builder.py         # Fluent builder (MockChangeBuilder) для синтетической сборки Change-пакетов
│   ├── unit/                         # Модульные тесты инвариантов
│   │   ├── test_schemas.py           # Валидация 10 схем JSON Schema 2020-12 и strict-режима
│   │   ├── test_templates.py         # Self-validation всех шаблонов process/templates
│   │   ├── test_frontmatter.py       # Парсинг YAML frontmatter в markdown
│   │   ├── test_graph.py             # Топологическая сортировка и цикл-детектор в задачах
│   │   ├── test_integrity.py         # Спецификационные якоря #REQ-* и решения #DEC-*
│   │   ├── test_fsm.py               # 18 канонических статусов, допустимые переходы, гейты
│   │   ├── test_fsm_mutations.py     # Семантические мутационные тесты (T1-T8, N10, lock-хэш)
│   │   ├── test_hasher.py            # Чувствительность sha256 content_hash к изменениям дистрибутива
│   │   ├── test_evidence.py          # Evidence runner: классификация и YAML
│   │   ├── test_queue.py             # Производная очередь и deltafuse next
│   │   ├── test_board.py             # Снимок доски fuse-map (schema_version 1)
│   │   ├── test_halt_contract.py     # HS-001: next --json halt — кнопки хоста; pack не в адаптерах
│   │   ├── test_leash.py             # LS-001–003, LS-007: write envelope, deltafuse leash, orphan, host MUST
│   │   ├── test_llm_adapter.py       # Skills — привязка воркера (LLM), не Ядро
│   │   ├── test_bench_human_wait.py  # Журнал бенча: гейт, ждущий человека, не считается попыткой модели
│   │   ├── test_first_write.py       # SK-001: шаблон Intake/Analyze/Decompose проходит гейт; синонимы YAML
│   │   └── test_context.py           # Контекстные бюджеты и фазовые контракты
│   ├── integration/                  # Интеграционные тесты
│   │   ├── test_installer.py         # Установка, --force, LS-004 hook/CI template
│   │   ├── test_layout.py            # Проверка эталонной раскладки продукта, lock-файлов и навыков
│   │   └── test_validator_cli.py     # CLI: next --explain, validate-layout, init checks its layout, evidence
│   ├── e2e/                          # Сквозные симуляции жизненного цикла
│   │   ├── test_golden_workflow.py   # Эталонный цикл фичи: 7 шагов от intake до verify, затем archive
│   │   ├── test_noop_workflow.py     # Цикл невоспроизведённого бага (not-reproduced) и архивация
│   │   ├── test_terminal_workflows.py# Невоспроизводимые и отклонённые сценарии
│   │   └── test_failure_modes.py     # Негативные гейты, циклы задач, потеря/порча request.md
├── .github/workflows/test.yml        # CI матрица: Linux, Windows, macOS x Python 3.10-3.14
├── pyproject.toml                    # Конфигурация проекта, метаданных и pytest
└── tests/README.md                   # Руководство по запуску тестов и CLI
```

---

## 3. Детализированная матрица тестовых наборов

### Набор 1. Структурные тесты схем и шаблонов (`tests/unit/test_schemas.py`, `test_templates.py`)
* **1.1. Мета-схемы**: все 10 схем в `process/schemas/*.schema.yaml` компилируются по стандарту JSON Schema Draft 2020-12.
* **1.2. Self-Validation шаблонов**: каждый файл-шаблон в `process/templates/**` на 100% валидируется своей схемой:
  - `change.yaml` -> `change.schema.yaml`
  - `tasks/TASK-001-template.md` (frontmatter) -> `task.schema.yaml`
  - `slices/SLICE-01.md` (frontmatter) -> `slice.schema.yaml`
  - `_capabilities.yaml` -> `capability.schema.yaml`
  - `decisions/DEC-0000-template.md` -> `decision.schema.yaml`
  - `evidence/red/evidence.yaml` -> `evidence.schema.yaml`
  - `coverage.yaml` -> `coverage.schema.yaml`
  - `routing.yaml` -> `routing.schema.yaml`
  - `spec-delta.md` (frontmatter) -> `spec-delta.schema.yaml`
* **1.3. Strict-режим (`unevaluatedProperties: false` / `additionalProperties: false`)**:
  - Подача лишних полей в корневые документы или frontmatter приводит к гарантированной ошибке валидации.
  - **Исключение (AB-05 / RM-022):** у `routing.yaml` неизвестные ключи верхнего уровня (в том числе `schema_version`) игнорируются; объекты claims остаются строгими.

---

### Набор 2. Тесты графов, ссылочной целостности и якорей (`tests/unit/test_graph.py`, `test_integrity.py`)
* **2.1. DAG задач (Task Graph)**:
  - Топологическая сортировка задач по `depends_on`.
  - Обнаружение циклических зависимостей (`TASK-001 -> TASK-002 -> TASK-001`) с информативной ошибкой.
* **2.2. Спецификационные якоря (`spec_refs`)**:
  - Парсинг заголовков спецификаций (`# REQ-...`, `# SC-...`).
  - Проверка существования целевых якорей.
  - Path containment: `spec_refs` / `design_ref` after `resolve()` must stay inside the product repository root (`../` is rejected).
  - Spec-root guard (N10): если `docs/spec` отсутствует при наличии `spec_refs`, генерируется ошибка валидации, а не тихий пропуск.
* **2.3. Decision Anchors**:
  - Ссылка `design_ref: docs/decisions/DEC-...` требует статус решения `accepted`, записанный `deltafuse decide`. Статусы `proposed` и `rejected`, и ручной `accepted` без журнала, блокируют гейт `analyzed`/`specified`.

---

### Набор 3. Конечный автомат, семантические мутации и гейты (`tests/unit/test_fsm.py`, `test_fsm_mutations.py`)
* **3.1. Таблица гейтов и свёртка** (`core/gates.py`, `tests/unit/test_p9_gates.py`, `docs/state-machine.md` генерируется из таблицы):
  - Семь гейтов по порядку: `intake`, `analyzed`, `specified`, `decomposed`, `declared`, `implemented`, `converged`; перед каждым - префикс `open.*`.
  - Статусов нет: состояние Change, задачи и среза сворачивается из записей `gate`/`done`/`decide` (`void_from`)/`archive` журнала Change.
  - Закрытие без сходимости - вердикт человека `decide --close` (`rejected`, `duplicate`, `superseded`, `not-reproduced`).
* **3.2. Семантические мутационные инварианты (T1–T8, N10)**:
  - **T1**: Зелёный отчет `phase: green` в папке `evidence/red/` строго отвергается.
  - **T2**: Red evidence с `result: passed` или `exit_code: 0` (кроме `not-reproduced` и `already-green`) отвергается.
  - **F-009 / declared**: `already-green` допускается, если публичный оракул уже зелёный; Red судится по поведению, доступ теста к `._` / `_private` не проверяется (3.4, решение владельца 4).
  - **F2 / implemented**: на `route: code` Green, отвечающий на `already-green` Red, гейт `implemented` не закрывает — сравнивать не с чем, дельта не доказана. Такой Change закрывается по no-op ветви (терминальный `not-reproduced`).
  - **F4 / implemented**: Red-запись замораживает тесты, которые Red зафиксировал упавшими (`red_oracle_tests`, формат 2), по нормализованному AST: тело с декораторами и, внутри модуля теста, его класс, то, на что он ссылается по имени (транзитивно), `pytestmark`, хуки, autouse-фикстуры, код модуля. Целиком: каждый существующий `conftest.py` на пути до корня (отсутствующие в запись не пишутся - кандидаты вычисляются по пути теста, и появившийся позже даёт отказ «was added»), другие объявленные Python-модули без тестов, конфиги pytest на пути (байты), Java и данные (байты). Гейт и `evidence --phase green` отвергают расхождение, называя тест или файл: ослабление ассерта, удаление, переименование, `skip`/`xfail`, подмена фикстуры в модуле, любая правка или добавление `conftest.py` на пути, правка конфига не дают Green. Green также прогоняет замороженные тесты отдельно через pytest - без выбора тестов Worker'а, без `-p`, `PYTEST_ADDOPTS`, `PYTEST_PLUGINS`, с его опциями конфигурации (`oracle_isolation`): новый тест, патчащий продукт, или `-p plugin` дают отказ, честный Green с `-o ...` проходит; гейт отвергает Green без этого прогона, если раннер дал отчёт. Не отвергаются: новые тесты в том же файле, несвязанные функции модуля, комментарии, форматирование, новые импорты (`tests/unit/test_red_oracle_units.py`, `test_red_oracle_scope.py`, `tests/integration/test_frozen_red_oracle.py`). Red без отчёта раннера несёт прежний `red_oracle`; запись `red_oracle_tests` без `version` (предрелизная) отвергается с просьбой снять Red заново. Не ловится: Java по методам (заморожена по файлу; по методам - после проверки на реальном Maven/Gradle), изоляция для Maven/Gradle, транзитивные хелперы в модулях, не объявленных в Red, плагины из entry points (в изолированном прогоне загружаются). Ложный отказ возможен при правке несвязанной фикстуры в `conftest.py` на пути - он заморожен целиком.
  - **implemented / покрытие Red**: гейт сам проверяет, что Green-запись прошла `tests.failed` своего Red (`green_coverage_errors`); раньше это проверялось только при записи evidence, а запись создавалась и при провале, так что Green по другому тесту закрывал гейт там, где нет изолированного прогона (JVM: Java заморожена по файлу). `tests/unit/test_implemented_gate_coverage.py`, `test_the_gate_checks_coverage_where_there_is_no_per_test_freeze`.
  - **Аудит 2026-11-17 / доказательства** (тесты названы в скобках):
    - *Одна раскладка продукта* (FE-2, FE-4, FE-10; `tests/unit/test_product_layout.py`): заморозка Red, `base_revision` и бюджет спрашивают `core/product_layout.py`. Тест замораживается, где бы он ни лежал (`app/test_x.py`, `test/**`, файл, названный командой); evidence устаревает при правке любого файла под корнями кода, включая тесты; хеши не зависят от переводов строк.
    - *Тесты задачи* (FE-1; `test_red_sibling_tests.py`): тест, который Red другой задачи записал упавшим, - тест той задачи, в том числе в общем файле и в общем прогоне. Описанное ограничение: если тесты двух задач написаны до первого Red и Red второй задачи снят по всему набору, ядро узнаёт о чужом тесте только при Red первой задачи - тот получает отказ с именем записи, взявшей тест, и командой пересъёмки.
    - *Команда раннера читается один раз* (FE-3, FE-12, FE-13, FP-6; `test_runner_spellings.py`): pytest - это `pytest`, `python[3[.x]]|py [опции интерпретатора] -m pytest`, `uv|poetry|pipenv|pdm|hatch|rye run ...`; Maven/Gradle - `mvn`, `mvnw`, `gradle`, `gradlew` с любым каталогом и `.cmd`/`.bat`. Запись `workflow.test_commands` разбирается как в shell (кавычки). Команда, запускающая pytest/Maven/Gradle через обёртку, которую ядро не читает (`pipx run pytest`, `bash -c`), отвергается, а не принимается по коду выхода. Раннеры без читаемого отчёта (`npm test`, `cargo test`, `go test`) судятся по коду выхода, как раньше.
    - *Весь набор - белый список* (FE-8; `test_suite_allowlist.py`): к команде набора можно добавить только опции вывода, журнала, параллельности, offline, фазы жизненного цикла Maven, задачи `test|check|build|clean` Gradle, каталог pytest, не оставляющий тестовых файлов снаружи. Любая другая опция - отказ с её именем; выход: объявить команду целиком в `workflow.test_commands`.
    - *JVM-отчёты* (FE-5, FE-9; `test_surefire_ids.py`, `test_jvm_reports_found.py`, настоящий Maven 3.9 / Surefire и Failsafe 3.5.4 / JUnit 5.12, пропускаются без `mvn`): идентификатор теста - класс из `<testsuite name>` и метод, а не `@DisplayName`; `@Nested` с именем сворачивается в класс верхнего уровня, при совпадении идентификаторов берётся худший исход. Отчёты ищутся во всех `target/{surefire,failsafe}-reports` и `build/test-results/<task>` на любой глубине. Не проверено: Gradle на настоящей сборке; Kotlin-класс в файле с другим именем находится по объявлению в файле, но не по `-Dtest=`-поиску файла.
    - *Срез из одних superseded-задач* (FE-7; `test_superseded_slice_converges.py`): claim доказан `already-green` Red этих задач, чьи тесты обязан пройти verification; `cancelled` по-прежнему оставляет claim без задачи.
    - *Семейства имён* (FE-6, решение Р7; `test_name_family_routing.py`): только имена событий/ключей ровно вида `family.member` в бэктиках; пакеты, классы и свойства (больше двух сегментов или первый сегмент из `NOT_A_FAMILY`) семействами не считаются.
    - *Бюджет и штамп* (FE-11, FE-14; `test_budget_encoding.py`, `test_evidence_stamp_round_trip.py`): бюджет считает текст в любой кодировке; штамп evidence считается по записи после YAML-цикла.
  - **T3**: Гейт `converged` падает, если хотя бы одна задача не закрыта (вычисленное состояние `pending`, `declared`, `blocked`). `cancelled` и `superseded` — терминалы (F-005 / RM-005); Verify не снимается.
  - **T4**: Evidence, ссылающееся на несуществующую задачу (в том числе при пустом каталоге `tasks/`), отклоняется.
  - **T5**: `change.yaml` без статуса (3.4): ключ `status` отвергает `change.schema.yaml` (`additionalProperties: false`); состояние сворачивается из `receipts.jsonl`, и гейт, записанный не по порядку, — ошибка цепочки.
  - **T7**: Битая ссылка на якорь в спецификации отклоняется.
  - **T8**: Повторная архивация при наличии существующего архива запрещена (неизменяемость архива, отказ от `rmtree`).
  - **N10**: Отсутствие каталога `docs/spec` при наличии ссылок на требования отвергается.
  - **F-010 / specified**: гейт `specified` требует живые файлы под `docs/spec/**`, валидный `_capabilities.yaml` и (для `none`) якоря в `spec_refs`; одного `spec-delta.md` недостаточно.
  - **PP-04 / SPEC-003**: EARS WHEN/SHALL рядом с RFC 2119; стиль, не гейт и не `.kiro`.
  - **PP-06 / KI-07 / declared**: optional PBT (Hypothesis-класс); skip без локального runner; не замена hidden suite; не Cucumber.
  - **F-008 / analyzed**: экстрактор и slice claims принимают стабильные ID из `request.md` (`CR-*` и ярлыки `O1`/`E1`); coverage по-прежнему 100% mapped.
  - **Q-001 / analyzed**: гейт `analyzed` только при routing+slices+coverage на диске; `next` всегда один Analyze pass (routing | один slice | coverage); routing первым шагом. `workflow.call_width` убран в 3.3.6. Specify для feature не снимается.
  - **AN-001 / analyzed**: каждый distinct `primary_capability` в `routing.yaml` покрыт slice-файлом с тем же полем; один `SLICE-01` на две capability валит `analyzed`.
  - **AN-002 / analyzed**: ``done` пишет матрицу из routing+slices при записи гейта; unknown top-level keys на `coverage.yaml` не валят гейт; воркер не hand-write YAML.
  - **AN-003 / specified**: `next` один срез Specify; spec-delta added/modified только в slice `spec_refs`; F-010 live spec не снимается.
  - **Q-005 / Q-006**: `route: code|docs|ops` (нет поля = `code`). docs/ops: `allowed_paths` вне src/tests, Verify без product pytest; Implement для `code` не ослабляется. Hidden code suite не применяется к docs/ops.
  - **AB-02 / AB-05 / analyzed**: skill не требует единственный `SLICE-01`; неизвестные ключи верхнего уровня `routing.yaml` (в т.ч. `schema_version`) не валят `analyzed`. Два slice-файла не заменяют live spec (F-010).
  - **AB-04 / analyzed**: `analysis.md` необязателен; гейт `analyzed` = routing+slices+coverage.
  - **F-006 / implemented, converged**: Green/regression/verification с `base_revision`, не совпадающим с хешем `docs/spec/**` + корней кода продукта (`workflow.code_roots`, иначе `src/**` и `tests/**`; одна раскладка - `core/product_layout.py`; переводы строк не учитываются), отвергаются (stale evidence).
  - **LS-006 / declared, implemented, converged**: schema-valid evidence без штампа ядра (`recorded_by` + hash прогона) не закрывает гейт; `deltafuse evidence` штампует файл. syntax-error по-прежнему не authentic Red.
  - **LS-007 / host**: контракт leash Host MUST режет write-tools по `write` ответа `next --json`; generated Intake skill не учит писать `src/**`. Fuse-map UI и кнопки Cursor вне `src/deltafuse/**`.
  - **Q-008 / converged**: `spec-delta.md` `added`/`modified` должны существовать в `docs/spec/**`; `removed` не должны. Пакет без `spec-delta.md` (S04) не требует сверки. Архив не merge SSOT.
  - **Lock Hash**: Несовпадение `change.yaml.framework.content_hash` со значением из `.deltafuse/lock.yaml` отклоняется.

---

### Набор 4. Инсталлятор, целостность и раскладка (`tests/integration/test_installer.py`, `test_layout.py`)
* **4.1. Fresh Install**:
  - Разворачивание структуры `.deltafuse/`, `docs/{intake,changes,spec,decisions,archive}`, адаптеры `.agents/`, `.cursor/`, `.gemini/`.
  - Copy: маркеры `# DO NOT EDIT: generated by DeltaFuse installer.` и `.deltafuse-generated.yaml` на каждый скилл.
  - Link (фреймворк внутри продукта): относительные symlink на `process/skills/<name>`, маркер `mode: link` в корне адаптера.
* **4.2. Идемпотентность и защита данных**:
  - Пользовательские спецификации, решения и конфиги не затираются при повторном запуске.
  - Флаг `--force` обновляет только управляемые фреймворком файлы.
* **4.3. Валидатор раскладки (`deltafuse validate-layout`; его же запускает `deltafuse init` после установки)**:
  - Проверка структуры репозитория, соответствия `config.yaml` <-> `lock.yaml` (версия, источник, хэш, `workflow.auto_accept_decisions`), отсутствия легаси-каталогов (`docs/process`, `docs/init`, `docs/todo`).

---

### Набор 5. Контекстные бюджеты и контракты (`tests/unit/test_context.py`)
* **5.1. Token Estimator**:
  - Estimator A04-01: UTF-8 bytes / 3.75, independent of file type and script (calibrated 2026-09-21; an estimate, not an upper bound). Optional `DELTAFUSE_TOKENIZE_URL` (`POST /tokenize`); never chat completions (Q-004).
  - Missing files and paths outside `repo_root` are errors, not silent skips; duplicate resolved paths count once.
* **5.2. Интеграция в FSM и CLI**:
  - Валидация frontmatter слайсов (`context_budget`) в `validate_change_package`.
  - **F-002 / decomposed, declared, implemented**: TASK требует `context_budget`; `spec_refs`+`allowed_paths` не могут превышать бюджет (`spec_ref` с якорем считается разделом требования, без якоря — файлом целиком); `changed_paths` сверяются с `PHASE_CONTRACTS` (не sandbox ADR/Pact).

---

### Набор 6. E2E Сквозные сценарии (`tests/e2e/`)
* **6.1. Golden Workflow (`test_golden_workflow.py`)**:
  - 7 шагов и закрытие в архив: `intake -> analyze -> specify -> decompose -> declare -> implement -> verify`; `tests/e2e/test_next_done_lifecycle.py` ведёт Change только через `next` и `done`.
* **6.2. No-op & Not-reproduced (`test_noop_workflow.py`)**:
  - Исследование багов, генерация `not-reproduced` evidence, переход Change в `not-reproduced`, архивация терминального пакета.
* **6.3. Failure Modes (`test_failure_modes.py`)**:
  - Проверка инварианта `request.md`: удаление файла или требований `CR-*` ломает пакет и выявляет orphan claims.
  - Циклические задачи блокируют гейт декомпозиции.

---

### Набор 7. Агент-агностичный Worker bench (`tests/unit/test_bench_human_wait.py`, `src/deltafuse/bench/journal.py`; init/score/compare и их тесты — в deltafuse-bench)

Ядро **не вызывает** модель. Mock `deltafuse eval` (one-shot dump пакета) удалён в 2.4.0.

* **7.1. Init**: `deltafuse-bench init M01-cooldown` (пол) или `M02-policy-stats` (фронтир). Worker sandbox + seed spec/code + intake. Публичный API M02 (`peak_rate`, `token_rejects`, `reject_threshold`, `stats.py`) задан во intake. В дереве нет `oracle.yaml` и hidden suite. Непустой существующий каталог — отказ и команда пересоздания; `--force`/`-f` стирает и ставит заново. Успешный init печатает короткий промпт для агента (`deltafuse next`). Промпт не называет `bench score`. `BENCH.md` не велит воркеру запускать `bench score`.
* **7.2. Score**: только с `--pack` / `DELTAFUSE_BENCH_PACK`. Headline `score` = `0.6 * correctness + 0.4 * process` при журнале retries; без журнала `score=n/a`, не 100. `correctness` — взвешенные oracle points (hidden по тестам; presence / already-past не входят). `process`/`efficiency` из `.deltafuse/bench-journal.jsonl` (ядро пишет все CLI-команды; `done` — с `errors` по одной находке шлюза; его отказ - попытка шлюза для повторов T3, если требование, на котором он встал, не человека). `--out-file` внутри песочницы — ошибка. Hidden traceback в JSON только с `--verbose`. Воркер журнал не пишет и не самоотчитывается.
* **7.3. Compare**: два JSON scorecard; сначала `score`, затем вектор шагов + `first_fail`. `M01` — пол; `M02` — фронтир (два capability / policy / stats).
* **7.4. CLI**: `deltafuse-bench init|score|compare` (бенч, 3.3.9); `--stage`, `--json`, `--label`, `--out-file`. Попытки (`cycles`) бенч собирает из журнала продукта через `deltafuse.bench.journal`, без LLM.

---

## 4. Консольные команды для инженера и агентов

```bash
# 1. Запуск полного набора автоматических тестов (параллельно, pytest-xdist из extras dev)
python -m pytest -n auto

# 2. Записать то, что выполнено (бит шага, затем гейты; после converged - закрытие в архив)
deltafuse done docs/changes/CHG-001-test

# 3. Все гейты Change и ответ каждого требования (только чтение)
deltafuse next docs/changes/CHG-001-test --explain

# 4. Прогон команды и запись evidence YAML (ядро, без LLM)
deltafuse evidence docs/changes/CHG-001-test --phase red --task TASK-001 --changed-path tests/test_foo.py -- pytest tests/test_foo.py -q

# 5. Следующее требование (без LLM)
deltafuse next
deltafuse next --human

# 5a. Сквозной режим: halt JSON и запись клика Human Gate (не auto-accept)
deltafuse next --json
deltafuse decide docs/changes/CHG-001-test --decision DEC-0001 --status accepted

# 6. Снимок доски для fuse-map (без записи в продукт)
deltafuse board . --json

# 7. Агент-агностичный Worker bench (диск, без LLM)
deltafuse-bench init M02-policy-stats ./m02
deltafuse-bench score ./m02 --pack <deltafuse-bench-checkout> --json --label cursor+opus-5 --out-file ../scores/opus.json
deltafuse-bench compare ../scores/opus.json ../scores/flash.json
```

---

## 5. Непрерывная интеграция (CI Matrix)

Тестовый комплекс выполняется в GitHub Actions (`.github/workflows/test.yml`) по матрице:
- **Операционные системы**: `ubuntu-latest`, `windows-latest`, `macos-latest`
- **Версии Python**: `3.10`, `3.11`, `3.12`, `3.13`, `3.14`
- **Шаги проверки**:
  1. `python -m pytest -v -n auto` (полный набор unit, integration, e2e)
