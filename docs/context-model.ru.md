# Context Model and Slicing

DeltaFuse построен на парадигме строго ограниченных контекстов (Bounded Contexts). Любая операция искусственного интеллекта выполняется в минимальном окне внимания, достаточном для решения задачи, что исключает галлюцинации, размывание требований и неконтролируемое изменение кода.

---

## Проблема монолитного контекста

При подаче в контекст модели всей кодовой базы, документации и истории правок возникают критические деградации:
1. **Context Pollution**: нерелевантные куски кода и старые обсуждения влияют на принятие текущих решений.
2. **Hallucinations & Scope Drift**: модель додумывает связи и берется исправлять код, который её не просили трогать.
3. **Потеря трассируемости**: невозможно точно установить, какое именно требование привело к появлению конкретной строки кода.

DeltaFuse решает эту проблему через **слайсинг** (Context Slicing) — расщепление изменений на изолированные срезы с формальными декларативными контрактами на входы и выходы.

---

## Метамодель возможностей (Capability Metamodel)

В основе разбиения системы лежит каталог функциональных возможностей продукта (Product Capabilities). Фреймворк фиксирует универсальные классы:

- **Domain** — крупная предметная область системы (например, `identity`, `billing`, `documents`);
- **Capability** — неделимая единица функциональной ответственности, предоставляющая наблюдаемый результат;
- **Requirement (`REQ-*`)** — атомарное нормативное требование к поведению системы;
- **Scenario (`SC-*`)** — конкретный сценарий выполнения или граничный случай требования;
- **Policy** — сквозное правило или инвариант, применяемый ко множеству capabilities (например, `policy.security`, `policy.audit`);
- **Integration Boundary** — граница интеграции с внешней системой;
- **Actor** — участник процесса (пользователь, сервис, таймер);
- **Entity** — доменная сущность, которой владеет capability.

---

## Каталог продукта (`docs/spec/_capabilities.yaml`)

Принятый каталог возможностей продукта является нормативным источником для маршрутизации:

```yaml
schema_version: 3

domains:
  identity:
    summary: Управление пользователями и контроль доступа
    responsibility: Отвечает за идентификацию пользователей, учетные данные и токены сессий.
    capabilities:
      authentication:
        summary: Аутентификация пользователей и первичная выдача токенов
        type: business
        status: active
        responsibility: Проверяет учетные данные и генерирует первичные access-токены.
        excludes:
          - Управление жизненным циклом сессий и отзыв токенов
          - Назначение ролей и гранулярных прав
        actors:
          - anonymous-user
          - registered-user
        entities:
          - credentials
          - authentication-attempt
        events:
          - authentication-succeeded
          - authentication-failed
        spec:
          - docs/spec/identity/authentication.md
        policies:
          - policy.security
        code_roots:
          - src/identity/auth
        test_roots:
          - tests/identity/auth
        depends_on:
          - identity.session-management
      session-management:
        summary: Управление сессиями, обновление токенов и выход из системы
        type: business
        status: active
        responsibility: Отслеживает активные сессии, обновление токенов и тайм-ауты.
        excludes:
          - Хеширование паролей и валидация первичных данных
        entities:
          - session
          - access-token
          - refresh-token
        events:
          - session-created
          - session-refreshed
          - session-expired
        spec:
          - docs/spec/identity/session.md
        policies:
          - policy.security
        code_roots:
          - src/identity/session
        test_roots:
          - tests/identity/session
        depends_on: []

policies:
  policy.security:
    summary: Стандарты безопасности и базовые требования шифрования
    spec:
      - docs/spec/policies/security.md
    applies_to:
      - identity.*
```

Запись `code_roots` — префикс каталога: `src/ratelimit`, `src/ratelimit/` и `src/ratelimit/**` владеют всем деревом под ним. `dir/*` владеет только файлами, лежащими прямо в `dir`, без подкаталогов: так каталог, чьи подкаталоги нужны другой capability, всё же отдаёт свои файлы владельцу (`markdown/*` рядом с `markdown/extensions/`). Корни `active` capability не пересекаются: `dir/*` пересекается с таким же `dir/*` и с корневым деревом, которое есть сам `dir` или его предок, но не с `dir/sub/`. Черновик с корнем `dir/*`, в котором есть файл прямо в `dir`, останавливает Change на `analyzed`, как и любой унаследованный код.

### Controlled Open-World Assumption
Каталог считается полным относительно **текущей принятой спецификации**, но не считается полным относительно всех будущих требований:
- Если входящий запрос укладывается в границы существующей capability, он маршрутизируется в неё (`matched`).
- Если запрос затрагивает спорную границу нескольких capabilities, маршрутизация возвращает статус `ambiguous` и требует уточнения.
- Если запрос требует принципиально новой ответственности, агент формирует `capability-gap`, предлагает проект расширения каталога (`catalog delta`) и ожидает решения человека (Human Gate).

### Критерии выделения новой Capability
Новая capability создаётся только при наличии:
1. Отдельной наблюдаемой продуктовой ответственности;
2. Собственных независимых сущностей, инвариантов и жизненного цикла;
3. Необходимости изолированного тестирования и развития без связывания с соседними модулями.

---

## Маршрутизация и нарезка слайсов (Slicing)

### Двухпроходный анализ (Two-Pass Analysis)
1. **Pass A: Routing**
   - На входе: только `request.md` и `_capabilities.yaml`.
   - Цель: распределить входящие claims (`CR-*`) по owning capabilities без загрузки текста спецификаций и кода.
   - Выход: `routing.yaml`.
2. **Pass B: Slice Analysis**
   - На входе: один срез требований и **только** файлы спецификации, привязанные к выбранным capabilities.
   - Цель: описать границы среза, выявить противоречия и вопросы.
   - Выход: `slices/<capability>.md` - группа claims, направленных в эту capability; состав считает Ядро, прозу пишет Воркер. Две primary capability - два среза; одна capability на несколько срезов не делится.

---

## Декларативные контекстные контракты (Skill Context Contracts)

Каждый рабочий шаг фреймворка подчиняется строгому контекстному контракту:

```yaml
context:
  reads:
    required: []
    optional: []
  writes: []
  must_not_read: []
  must_not_write: []
  budget:
    max_tokens: 8000
    max_files: 5
  escalation:
    on_missing_context: stop-and-ask
    on_budget_exceeded: split-slice
```

### Матрица контекстов жизненного цикла

| Шаг процесса | Разрешённый контекст на чтение (Reads) | Запрещённый контекст (Must NOT read) | Результат (Writes) |
|---|---|---|---|
| **Intake** | Сообщение пользователя, файлы в `docs/intake/**`, шаблоны. | `docs/spec/**`, код, тесты, задачи, decisions. | `change.yaml`, `request.md` |
| **Route & Analyze** | `request.md`, `_capabilities.yaml`, точечные модули спеки для выбранного слайса, принятые decisions. | Вся кодовая база, несвязанные модули спецификации. | `routing.yaml`, `slices/**`, `coverage.yaml` (опционально `analysis.md`) |
| **Specify** | Один слайс, файлы из `spec_refs` (`next`), принятые decisions. Не всё дерево `docs/spec/**`. | Код продукта, чужие модули спеки. | Файлы `spec_refs` этого среза, `spec-delta.md` |
| **Decompose** | Один специфицированный слайс, точные требования (`REQ-*`), интерфейсы модулей. | Весь сырой интейк, несвязанный код, чужие Changes. | Задачи `tasks/TASK-NNN-*.md` |
| **Declare** | Ровно одна задача, ссылки на спеку, тестовые фикстуры, публичные контракты. | Внутренняя реализация продуктового кода. | Новый/изменённый тест, `evidence/red/` |
| **Implement** | Ровно одна задача, упавший тест, Red evidence, разрешённые файлы кода. | Другие задачи, нерелевантные файлы репозитория. | Минимальный код, `evidence/green/` |
| **Verify** | `coverage.yaml`, summaries задач, evidence, дифы спеки и кода. | Загрузка полных файлов, не затронутых дельтой. | `done` или issue (`deltafuse issue`) о том, что не так; ядро закрывает Change и переносит в архив |

**Где Change маршрута `code` держит код: `workflow.code_roots`.** Declare, Implement и Verify читают и пишут `src/**` и `tests/**`, пока `.deltafuse/config.yaml` не задаёт `workflow.code_roots`; тогда эти два глоба заменяются заданными везде, где они ограничивают Change: в контрактах фаз (`allowed_read`/`allowed_write` и envelope `deltafuse next`), в `allowed_paths` задач на гейте `decomposed`, в границе слайса без целевых путей, в проверке достижимого Green и в правиле leash о «бесхозной» правке продукта. Код и тесты модуля лежат под одним глобом — Declare и Implement различаются задачами и `allowed_paths`, а не глобами. `docs/spec/**`, ops-глобы и маршруты `docs`/`ops` не меняются. Многомодульный Maven:

```yaml
workflow:
  code_roots: [audit-service/src/**, document-service/src/**]
```

Расширять значение по умолчанию до `**/src/**` не нужно: это открыло бы любой вложенный `src` (vendored-код, примеры).

### Политики эскалации
- **On missing context**: если агенту не хватает данных или спецификация неоднозначна — **Stop-and-Ask** (остановка и оформление вопроса/Decision вместо додумывания).
- **On budget exceeded**: если контекст слайса превышает установленный лимит — **Split-Slice** (деление слайса на более мелкие изолированные части).
- `deltafuse next` выбирает один Analyze pass за раз (routing, затем один срез capability, затем coverage), и `analyzed` не закрывается без `routing.yaml`, срезов на каждую routing primary capability и `coverage.yaml`. (`workflow.call_width` убран в 3.3.6: его никто не читал. Старый config или lock с ним принимается и игнорируется.)
- `route` Change (`code` по умолчанию, `docs`, `ops`) выбирает write-глобы Declare/Implement. `docs`/`ops` вне `src/**` и `tests/**`; Specify не снимается.

---

## Стабильная идентичность требований и сценариев

Для исключения битых ссылок при рефакторинге документации используются устойчивые символические идентификаторы:

- **Требование**: `REQ-<CAPABILITY>-<NNN>`  
  *Пример:* `REQ-AUTH-001: Валидация времени жизни refresh-токена`
- **Сценарий / Edge case**: `SC-<CAPABILITY>-<NNN>-<LETTER>`  
  *Пример:* `SC-AUTH-001-A: Попытка обновления с просроченным токеном вызывает 401 Unauthorized`

Задачи (`TASK-NNN`), тест-таргеты и матрица покрытия (`coverage.yaml`) ссылаются исключительно на стабильные идентификаторы `REQ-*` и `SC-*`, гарантируя неразрывную трассируемость от замысла до кода.
