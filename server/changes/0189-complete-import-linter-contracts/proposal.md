---
id: 0189
title: Закрыть пробелы контрактов import-linter в pyproject.toml
areas: [architecture, quality]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: sonnet
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-006]
---

# 0189. Закрыть пробелы контрактов `import-linter` в `pyproject.toml`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-006`, `P2`, `E1`, `A01.1`).

## Цель

Довести контракты `[[tool.importlinter.contracts]]` в [pyproject.toml](../../pyproject.toml#L80-L183) до полного покрытия всех архитектурных слоёв `app/` (включая `app.api.schemas`, `app.api.validation`, `app.api.openapi`, `app.api.shared` и запреты `werkzeug`/`flask_cors`/`pydantic`/`app.db.{init_db,rows}`), чтобы любые нарушения границ слоёв гарантированно блокировались на `make verify`.

## Контекст и проблема

В текущем коде (`HEAD dffae52`) нарушений слоёв `0`, но прямая проверка графа `grimp` показала, что 14 из 72 prod-модулей не входят ни в один `source_modules`, а действующие 7 контрактов пропускают (`kept=True`):
1. `app.api.schemas.*` → `flask`, `werkzeug`, `flask_cors`, `app.backend`, `app.api.routes`, `app.api.shared`;
2. `app.api.validation` → `app.db.scheme`, `sqlalchemy`, `app.backend`, `app.api.routes`, `app.api.shared`;
3. `app.api.openapi` → `flask`, `werkzeug`, `app.backend`, `app.api.routes`, `app.api.shared`; `app.api.shared` → `app.backend`, `app.api.routes`;
4. `app.db.scheme` → `app.config`, `app.request_status`, `werkzeug`, `flask_cors`, `pydantic`;
5. `app.db` и `app.backend` → `werkzeug`, `flask_cors`, `pydantic` (в C1/C2 — также `flask_cors`, `pydantic`);
6. `app.api.routes` → `app.db.init_db`, `app.db.rows`.

Кроме того, комментарий к C7 (`pyproject.toml:172`) перечисляет исключения `app.api.shared`, `app.api.schemas`, `app.api.openapi`, но пропускает `app.api.validation` (транзитивно импортирует `sqlalchemy` через `app.db.article.SerializedJson`).

## Инварианты

- Легитимные зависимости (`app.api.schemas.{base,articles} -> app.db.*`, `app.api.shared -> app.db.*`, `app.api.validation -> app.db.article.SerializedJson`, `app.api.openapi -> app.db.scheme.base.INT32_MAX`, `app.api.routes -> app.backend / app.db.{article,comment,user,auth,health}`) остаются разрешены.
- Новые самописные AST-чекеры в `quality/` не вводятся (`decisions/0019` §1.1.4) — используются только стандартные декларативные контракты `import-linter`.
- Правка защищённого `pyproject.toml` выполняется строго после `make approve-protected` от пользователя.

## Первопричина

В `#0154` контракты добавлялись точечно под конкретные замечания аудита `v1` (`006`), не синхронизируя общую матрицу пакетов `app.*` и запрещённых внешних библиотек (`werkzeug`, `flask_cors`, `pydantic`).

## Область изменений

- Защищённый конфиг (нужен `approved_protected.json`): `pyproject.toml:80-183` (расширение C1–C7 и добавление контрактов для `app.api.schemas`, `app.api.validation`, `app.api.openapi`, `app.api.shared`).
- Тесты качества: `quality/tests/test_quality_scripts.py` (дописать параметризованный тест на синтетическом графе `grimp` для всех 6 классов запрещённых рёбер выше).

## Ограничения

- Не переписывать prod-код `app/` ради новых контрактов: текущий код уже соблюдает все перечисленные границы.
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. Все 6 перечисленных классов нарушающих рёбер (`schemas -> flask/backend/routes/shared`, `validation -> db.scheme/sqlalchemy/backend/routes/shared` с `allow_indirect_imports = true` там, где есть транзитивный `SerializedJson`, `openapi -> flask/backend/routes/shared`, `shared -> backend/routes`, `db.scheme -> config/request_status/werkzeug/flask_cors/pydantic`, `db/backend -> werkzeug/flask_cors/pydantic`, `routes -> db.init_db/db.rows`) отклоняются `ForbiddenContract.check()` (`kept=False`).
- [ ] AC-02. Текущий код `app/` полностью проходит `lint-imports` и `make verify` без ошибок; комментарий C7 в `pyproject.toml` актуализирован.
- [ ] AC-03. В `quality/tests/test_quality_scripts.py` добавлен синтетический тест графа `grimp`, проверяющий срабатывание контрактов на нарушающих рёбрах.

## Проверочные сценарии

- AC-01, AC-03 (TDD Red → Green). Написать синтетический тест в `quality/tests/test_quality_scripts.py`, добавляющий запрещённые рёбра в граф `grimp` и прогоняющий все контракты из `pyproject.toml`: до правки `pyproject.toml` тест падает (`kept=True`), после правки — проходит (`kept=False`).
- AC-02. Запустить `make verify` → `QUALITY GATE PASSED`.

## Перед закрытием

1. Выполнить `black`, `make verify` и `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review` + `make check-review`).
3. Удалить `server/changes/0189-complete-import-linter-contracts/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и предложить сообщение коммита `#189 ...`.
