---
name: "run-change"
description: "Use to implement and close a DailyTeleFrog backend task from server/changes/ (slash command /run-change): verify approved.sha256, implement with TDD, run Quality Gate, pass self-review with review_gate.py, sync specs/docs, clean up changes/<slug>/, and run final make verify."
---

# Исполнение и закрытие задачи бэкенда DailyTeleFrog (`/run-change`)

Пошаговый сценарий реализации и закрытия задачи из `server/changes/`. Опирается на правила кодирования, REST API, БД и комментариев из [`dailytelefrog-backend`](../dailytelefrog-backend/SKILL.md) (без их дублирования), а также на [AGENTS.md](../../../AGENTS.md), [ARCH_INVARIANTS.md](../../../ARCH_INVARIANTS.md) и [changes/README.md](../../../changes/README.md).

## Обязательные ограничения

- **Только `server/` и `decisions/`:** клиент (`client/`) трогать запрещено.
- **Простые `git`-команды и запрет автокоммитов:** все `git`-вызовы запускаются отдельными простыми командами без `$(...)`, присваиваний, `;`, `||` и `2>/dev/null`; коммиты, PR и мержи выполняет **только пользователь**.
- **Защита утверждённой спеки (`approved.sha256`):** при `spec_required: true` запрещено менять `proposal.md`, `spec.md`, `design.md` и `approved.sha256`. Если в ходе реализации обнаружена ошибка, противоречие или невыполнимость утверждённой спеки — **немедленно остановись и эскалируй пользователю** (возврат к [`plan-change`](../plan-change/SKILL.md) и новому `make approve-spec`), а не обходи `approved.sha256`.
- **Пофайловое раскрытие перед Human Gate (`approved_protected.json`, `approved_tests.json`):** перед запросом у пользователя команд `make approve-protected` или `make approve-test-change` обязательно выпиши **пофайловый** список всех затрагиваемых защищённых файлов и тестов с конкретным описанием, что именно меняется в каждом файле (без объединения разных файлов в общие формулировки), и приложи готовые команды одобрения и коммита.

## Шаг 1. Выбор задачи и проверка готовности

1. Открой `server/changes/<slug>/proposal.md` (по указанному `<slug>` или первую открытую задачу по порядку [changes/ROADMAP.md](../../../changes/ROADMAP.md) при запросе «следующая задача»).
2. Проверь Definition of Ready по [changes/README.md](../../../changes/README.md): зависимости выполнены, сценарий актуален на текущем коде и `server/specs/{domain}.md`, открытых вопросов нет.
3. Если есть незакрытые вопросы или при `spec_required: true` отсутствует утверждённая спека (`spec.md` + закоммиченный `approved.sha256`) — остановись и переведи задачу в [`plan-change`](../plan-change/SKILL.md) (`/plan-change`).
4. **Явное проговаривание `spec_required: false`:** если задача идёт с `spec_required: false`, до начала реализации (либо вместе с вопросом по открытой развилке, если она есть) кратко проговори пользователю в чате обоснование, почему `spec.md` и Human Gate (`make approve-spec`) не требуются, и явно отметь, если уточнение `server/specs/{domain}.md` пойдёт как Direct Patch.

## Шаг 2. Ветка задачи и проверка `approved.sha256`

1. Проверь текущую ветку простой командой:

```bash
git branch --show-current
```

Если ветка `change-<slug>` ещё не создана, создай её от `main`:

```bash
git checkout -b change-<slug> main
```

2. **Только при `spec_required: true`:** проверь целостность утверждённой спеки простой командой из `server/` (при наличии `.venv` используй `.venv/bin/python`):

```bash
PYTHONPATH=.:quality python3 quality/spec_guard.py verify --change <slug>
```

Если проверка упала или `approved.sha256` не закоммичен пользователем — остановись и запроси Human Gate (`make approve-spec CHANGE=<slug>` + коммит).

## Шаг 3. Реализация по TDD и `dailytelefrog-backend`

1. Примени правила [`dailytelefrog-backend`](../dailytelefrog-backend/SKILL.md) и профильных скиллов по области задачи (`dailytelefrog-new-api-method`, `dailytelefrog-db-schema`, `dailytelefrog-decisions`).
2. Для багов и нетривиальной бизнес-логики выполни Red-фазу TDD до правок в `app/` и сохрани компактную выжимку падения теста (имя теста + 3–10 финальных строк).
3. Если менялся контракт API — синхронизируй `app/api/schemas/`, `app/api/registry.py` и выполни `make openapi`.
4. Сопоставь каждый обязательный `AC-*` (и `REQ-ID`) с конкретным тестом или воспроизводимой проверкой и проверь аналогичные места в границах задачи.

## Шаг 4. Завершение правок в `server/` и Quality Gate (до `target_fingerprint`)

1. **Заверши все правки в `server/` — включая отметки выполненных пунктов в `server/changes/<slug>/tasks.md`** — до снятия `target_fingerprint` на следующем шаге.
2. Прогони форматирование и проверки из `server/`:

```bash
python -m black app tests start.py quality deployment/scoped_env.py
make verify
make test
```

*(Если правка затрагивает только документацию/скиллы без кода `app/`/`tests/`, достаточно `make verify`. Согласованные правки защищённых конфигов/правил и защищённых тестов групп 1–4 оформляются строго через закоммиченные пользователем `approved_protected.json` (`make approve-protected`) и `approved_tests.json` (`make approve-test-change`).)*

## Шаг 5. Независимое ревью и `make check-review`

1. Проверь критерий пропуска ревьюера в [AGENTS.md](../../../AGENTS.md) (п. 9).
2. Если ревью не пропускается:
   - **Заморозка рабочего дерева:** после снятия `target_fingerprint` и до прохождения `make check-review` **не вноси никаких изменений в `server/` и `decisions/`** (включая `tasks.md`, `docs/REJECT_LOG.md`, `specs/` и `changes/`), иначе `compute_diff_fingerprint` не совпадёт.
   - Выполни [`dailytelefrog-self-review`](../dailytelefrog-self-review/SKILL.md): сними diff + `target_fingerprint`, запусти read-only `Pragmatic Diff Reviewer`, сохрани его JSON-вердикт **вне `server/`** (например, `/tmp/diff_review_<slug>.json`) и проверь гейт:

```bash
make check-review FILE=/tmp/diff_review_<slug>.json CHANGE=<slug>
```

   - При `APPROVE` (`exit 0`) — строго 1 прогон; при `REJECT` — исправь подтверждённые `BLOCKER`/`MAJOR` (с возвратом к Шагу 4: завершить правки, включая `tasks.md`, прогнать `black`, `make verify`, `make test`) и выполни **максимум 1 перепроверку** (итого ≤ 2 прогона; при повторном `REJECT` — остановка и эскалация пользователю).

## Шаг 6. Закрытие задачи и короткий финальный `make verify`

Выполняется **строго после** подтверждения всех обязательных AC и прохождения `make check-review` с `APPROVE` (или разрешённого пропуска ревью):

1. **Журнал замечаний:** если ревьюер указал проблемы в `findings` (любой критичности, на любом прогоне), допиши их в [docs/REJECT_LOG.md](../../../docs/REJECT_LOG.md) по его формату.
2. **Синк спецификаций и ADR:** перенеси изменения поведения в целевой `server/specs/{domain}.md` (или примени Direct Patch при `spec_required: false`, если затронуто описанное поведение) и при необходимости обнови напрямую затронутые ADR в `decisions/`.
3. **Удаление папки задачи:** удали `server/changes/<slug>/` в рабочем дереве и убери строку задачи из [changes/ROADMAP.md](../../../changes/ROADMAP.md) (если категория опустела — замени таблицу на `*Открытых задач нет.*`).
4. **Короткий финальный `make verify`:** после записи в `docs/REJECT_LOG.md`, синка `specs/`/`decisions/` и удаления `changes/<slug>/` выполни финальный `make verify`, чтобы подтвердить прохождение `quality/guard.py` (включая корректное полное удаление `approved.sha256`, `approved_tests.json` и `approved_protected.json`) и статических проверок. Повторный запуск ревьюера и `make test` на этом шаге не требуются, если код `app/`/`tests/` не менялся.

## Шаг 7. Финальный отчёт в чате

Выведи отчёт в компактном формате из [AGENTS.md](../../../AGENTS.md):
- `git diff --stat`;
- выжимку Red-фазы TDD *(если применимо)*;
- изменения контрактов и влияние на клиента *(если есть)*;
- список тестов *(если добавлялись/менялись)*;
- результаты `make verify`, `make test` и вердикт ревьюера (с учётом прогонов `make check-review` или пометкой о пропуске);
- **таблицу доказательств AC и проверенные аналогичные места** (строго по [образцу](../../../changes/README.md#подтверждение-и-закрытие), только в чате);
- обновлённую документацию *(если обновлялась)* и «Замечено по пути» *(только при реальном критичном баге, 1–2 строки)*;
- **короткое однострочное сообщение коммита:** `#<номер без ведущих нулей> <одна короткая фраза на русском, что сделано>` (опционально 1–3 строки тела только для неочевидных решений вне ADR/`specs/`, без таблиц и пересказа diff).
