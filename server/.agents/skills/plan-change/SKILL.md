---
name: "plan-change"
description: "Use to plan a DailyTeleFrog backend task in server/changes/ (slash command /plan-change): triage spec_required, resolve open questions, run grill, prepare spec.md/design.md/tasks.md, run read-only Spec Reviewer with review_gate.py, and pause at Human Gate."
---

# Планирование задачи бэкенда DailyTeleFrog (`/plan-change`)

Единый скилл постановки и планирования задач в `server/changes/`. Объединяет выбор/открытие задачи, триаж `spec_required`, закрытие открытых вопросов, `grill`, подготовку спеки/дизайна и независимое `Spec Review` перед Human Gate.

## Границы роли

- **Только планирование в `server/changes/`:** планировщик создаёт и правит только файлы внутри `server/changes/<slug>/` (и [changes/ROADMAP.md](../../../changes/ROADMAP.md) при заведении новой задачи).
- **Запрещено на этом этапе:** изменять `src/`, `tests/`, `openapi.json`, `specs/`, запускать `make approve-spec`, создавать/править `approved.sha256` и делать `git commit` (коммиты и `make approve-spec` выполняет **только пользователь**).
- **Простые `git`-команды:** любые проверки состояния (`git status --short`) выполняются отдельными простыми вызовами без `$(...)`, присваиваний, `;`, `||` и `2>/dev/null`.

## Шаг 1. Выбор или открытие задачи `changes/<slug>/`

1. Определи целевую задачу:
   - если пользователь указал `<slug>` или номер — открой `server/changes/<slug>/proposal.md`;
   - если запрос «следующая задача» — выбери первую открытую задачу по порядку [changes/ROADMAP.md](../../../changes/ROADMAP.md) с учётом зависимостей (см. [changes/README.md](../../../changes/README.md));
   - если заводится новая задача — проверь, не смешаны ли разнородные изменения (например, багфикс и новая фича); если смешаны, сразу предложи разделить на отдельные задачи. Создай `server/changes/NNNN-slug/proposal.md` по шаблону [specs/_templates/proposal.md](../../../specs/_templates/proposal.md) и добавь строку в `ROADMAP.md`.
2. Прочитай текущий код в затрагиваемой области, канонический [server/specs/README.md](../../../specs/README.md) и целевой `server/specs/{domain}.md`, [ARCH_INVARIANTS.md](../../../ARCH_INVARIANTS.md) и релевантные `accepted` ADR (включая [decisions/0019-accepted-risks-and-open-backlog.md](../../../decisions/0019-accepted-risks-and-open-backlog.md)). Установи технические факты (пути, символы, текущее поведение) самостоятельно.

## Шаг 2. Триаж `spec_required` и `recommended_model`

Проверь и зафиксируй в YAML-шапке `proposal.md` два обязательных поля:

### Чеклист `spec_required: true | false`

- **`spec_required: true`** — ставь, если выполняется хотя бы одно условие:
  - новая продуктовая фича;
  - новый или изменяемый API-эндпоинт, схема запроса/ответа, коды ошибок (`openapi.json`);
  - изменение схемы БД (`src/db/scheme/`), ограничений или индексов;
  - изменение Auth, прав доступа, матрицы ролей или транзакционных инвариантов;
  - нетривиальная бизнес-логика с граничными случаями и конкурентностью.
- **`spec_required: false`** — ставь для багфиксов без смены внешнего контракта, локального рефакторинга, инфраструктуры, контроля качества (`quality/`), тестов и документации.
  - В `proposal.md` по шаблону [specs/_templates/proposal.md](../../../specs/_templates/proposal.md) обязательно заполни: обоснование выбора `spec_required: false` (в «Контексте и проблеме» / «Ограничениях»), «Область изменений», «Критерии приёмки» (`AC-*`) и «Проверочные сценарии»; при необходимости добавь `tasks.md`.
  - Файлы `spec.md` и `approved.sha256` не создаются (если при закрытии затронуто описанное в `server/specs/` поведение, применяется Direct Patch).

### Выбор `recommended_model`

Выставь в YAML-шапке `proposal.md` поле `recommended_model: flash | sonnet | pro` по матрице из [AGENTS.md](../../../AGENTS.md#матрица-выбора-моделей):
- `flash` (`fast`) — тривиальные локальные правки, документация, синк текстов;
- `sonnet` (`coding_standard`) — стандартная реализация по понятной постановке/утверждённой спеке без сложной конкурентности;
- `pro` (`strong_reasoning`) — сложная бизнес-логика, схема БД, транзакции/блокировки, Auth, кросс-модульные изменения и процессные гарды.

## Шаг 3. Закрытие открытых вопросов и `grill`

1. **Открытые вопросы — сначала полные однозначные ответы:** если в `proposal.md` есть секция `## Открытые вопросы` или незакрытые развилки, не переходи к генерации спеки до получения однозначных ответов от пользователя на каждый вопрос. Если ответ неполный или допускает разные трактовки — задай уточняющий вопрос, не додумывай сам. Секцию `## Открытые вопросы` добавляй в `proposal.md` только по согласию пользователя, когда решение осознанно отложено.
2. **Обязательный `grill` при `spec_required: true`:** до написания `spec.md` проведи короткий структурированный `grill` (через `ask_question` или нумерованный список) по развилкам контракта API, матрицы ролей/доступа (гость / пользователь / автор / удалённый / бан / игнор), схемы БД, транзакций, крайних случаев и ошибок (`ErrorType`). Для мелких однозначных правок с `spec_required: false` `grill` не требуется.
3. **Подача развилок и вариантов:** не предлагай варианты как равнозначные, если один из них следует из принятых ADR (`decisions/`) или принципов проекта. Сразу явно указывай **рекомендуемый вариант**, объясняй, почему он согласуется с проектом, и сразу проговаривай **цену альтернатив** (компромиссы, риски, ограничения и последствия для клиента и кода) — без дополнительных вопросов со стороны пользователя.

## Шаг 4. Подготовка артефактов задачи

1. Обнови `proposal.md` по итогам `grill`: закрой решённые вопросы, зафиксируй инварианты, `AC-*` и проверочные сценарии.
2. Если `spec_required: false` — задача готова к реализации: проверь полноту `proposal.md` (и при необходимости `tasks.md`) и передай задачу в `/run-change` (Human Gate `make approve-spec` не требуется).
3. Если `spec_required: true` — подготовь в `server/changes/<slug>/`:
   - `spec.md` по шаблону [specs/_templates/spec.md](../../../specs/_templates/spec.md) (`ADDED` / `MODIFIED` / `REMOVED`, стабильные `REQ-ID`, сценарии `GIVEN / WHEN / THEN` и `Scenario Outline`; без имён внутренних Python-функций и SQL-индексов, см. [specs/README.md](../../../specs/README.md));
   - `design.md` по шаблону [specs/_templates/design.md](../../../specs/_templates/design.md) — при изменениях схемы БД, транзакций/блокировок или нетривиальной логики;
   - `tasks.md` по шаблону [specs/_templates/tasks.md](../../../specs/_templates/tasks.md) — рабочий чеклист шагов реализации.

## Шаг 5. Независимый read-only `Spec Reviewer` и `make check-review` (обязательно при `spec_required: true`)

1. Заверши все правки в `proposal.md`, `spec.md` и (если есть) `design.md` и не меняй их до прохождения `make check-review`.
2. Вычисли актуальный `target_fingerprint` спеки простой командой из `server/` (при наличии `.venv` используй `.venv/bin/python`):

```bash
PYTHONPATH=.:quality python3 quality/spec_guard.py fingerprint --mode spec_review --change <slug>
```

3. Запусти **нового** субагента с чистого контекста через `invoke_subagent`:
   - `TypeName: "research"` (`STRICT READ-ONLY`);
   - `Model: "pro"`;
   - `Role: "Spec Reviewer"`.

**Изоляция входа:** передай только `<slug>`, `target_fingerprint`, пути к `server/changes/<slug>/proposal.md`, `server/changes/<slug>/spec.md` (и `design.md`, если создан; `tasks.md` не передавай), согласованные ответы пользователя из `grill` и пути к базовым правилам. Не передавай собственные рассуждения и выводы планировщика.

### Шаблон промпта для `Spec Reviewer`

````text
Ты — независимый ревьюер спецификации (Spec Reviewer) в режиме STRICT READ-ONLY.
Проверь готовность и непротиворечивость спеки до начала реализации. Не требуй оверинжиниринга и косметики.

Задача: {slug}
Отпечаток спеки (target_fingerprint): {target_fingerprint}

Артефакты задачи (прочитай напрямую):
- server/changes/{slug}/proposal.md
- server/changes/{slug}/spec.md
- server/changes/{slug}/design.md (если существует)

Согласованные решения пользователя из grill:
{ТОЛЬКО ФАКТИЧЕСКИЕ ОТВЕТЫ ПОЛЬЗОВАТЕЛЯ}

Базовые правила (прочитай перед вердиктом):
- server/ARCH_INVARIANTS.md
- server/specs/README.md
- целевой server/specs/{domain}.md
- server/decisions/0019-accepted-risks-and-open-backlog.md

Что проверить:
1. Каждый обязательный AC из proposal.md покрыт проверяемыми REQ-ID и сценариями GIVEN/WHEN/THEN или Scenario Outline в spec.md.
2. В spec.md нет деталей внутренней реализации (имён Python-функций, модулей, SQL-индексов) и нет открытых противоречий с ARCH_INVARIANTS.md, принятыми ADR (включая 0019) и текущим server/specs/{domain}.md.
3. Покрыты негативные/граничные сценарии, права доступа, коды ошибок Problem Details и (если применимо) атомарность/конкурентность в design.md.
4. Не осталось незакрытых продуктовых или контрактных развилок.

Ставь REJECT (BLOCKER/MAJOR) только за реальные пробелы контракта, противоречия инвариантам/ADR, невыполнимые требования или непокрытые AC.

Верни краткое текстовое резюме и ОБЯЗАТЕЛЬНЫЙ JSON-блок строго следующего формата для quality/review_gate.py:

```json
{
  "mode": "spec_review",
  "change": "{slug}",
  "target_fingerprint": "{target_fingerprint}",
  "verdict": "APPROVE",
  "acceptance": [
    {
      "id": "AC-01",
      "status": "PASS",
      "evidence": "Покрыто REQ-XXX-001 (GIVEN/WHEN/THEN) и проверочным сценарием в proposal.md"
    }
  ],
  "findings": []
}
```

Правила JSON-блока:
- mode: строго "spec_review".
- change: строго "{slug}".
- target_fingerprint: строго переданный 64-символьный SHA-256.
- verdict: "APPROVE" или "REJECT".
- acceptance: непустой список по каждому AC-* из proposal.md; status — "PASS", "FAIL" или "INSUFFICIENT_EVIDENCE"; evidence — непустая конкретная ссылка на REQ-ID/сценарий или описание пробела.
- findings: список объектов {"severity": "BLOCKER"|"MAJOR"|"MINOR", "location": "файл:раздел", "summary": "суть"} (пустой список [], если проблем нет).
````

4. Сохрани JSON-блок из ответа `Spec Reviewer` во временный файл **вне `server/`** (например, `/tmp/spec_review_<slug>.json` или scratch-каталог) и прогони детерминированный гейт:

```bash
make check-review FILE=/tmp/spec_review_<slug>.json CHANGE=<slug>
```

5. **Лимит прогонов `Spec Reviewer`:**
   - **При `APPROVE` и `exit 0` у `make check-review`:** **строго 1 прогон** — переходи к Шагу 6 (Human Gate).
   - **При `REJECT` (или отказе `make check-review`):** устрани подтверждённые `BLOCKER`/`MAJOR` и пробелы `acceptance` в `proposal.md`/`spec.md`/`design.md`, пересчитай `target_fingerprint` и выполни **максимум 1 перепроверку** новым read-only `Spec Reviewer` + `make check-review` (итого **≤ 2 прогона**).
   - **При повторном `REJECT` (или отказе гейта на 2-м прогоне):** **остановись и эскалируй пользователю** с перечнем нерешённых замечаний.

## Шаг 6. Пауза на Human Gate (только при `spec_required: true`)

Строго **после** `APPROVE` от `Spec Reviewer` и `exit 0` от `make check-review`:
1. Представь пользователю компактное резюме подготовленной спеки (`spec.md`, при наличии `design.md` и `tasks.md`) и вердикт `Spec Reviewer`.
2. Попроси пользователя утвердить спеку и зафиксировать её хеш командой из `server/`:

```bash
make approve-spec CHANGE=<slug>
```

и закоммитить `server/changes/<slug>/approved.sha256` (вместе с `proposal.md`, `spec.md`, опционально `design.md`).
3. **Остановись.** Не начинай реализацию до фиксации `approved.sha256` пользователем; после утверждения реализация запускается через [`run-change`](../run-change/SKILL.md) (`/run-change`).
