# Роадмап бэкенда DailyTeleFrog

Открытые задачи бэкенда (`server/changes/`) сгруппированы по 6 постоянным категориям в порядке исполнения. Внутри каждой категории задачи отсортированы по приоритету (`P0 → P1 → P2`) и зависимостям.

По запросу **«следующая задача»** выбирается первая открытая задача сверху вниз по категориям с учётом зависимостей (см. [changes/README.md](README.md)). Статус полного аудита перед продуктовым этапом: **BLOCKED** ([2026-12-28-baseline-audit-v2.md](../docs/audits/2026-12-28-baseline-audit-v2.md), `P0 = 0`, `P1 = 2`, `P2 = 5`).

**Обозначения в таблицах:**
- **Спека (`spec_required`):** `true` — требуется дельта `spec.md` и фиксация `approved.sha256` перед кодом; `false` — достаточно `proposal.md` (и Direct Patch в `specs/` при необходимости).
- **Старт:** `auto` — готова к реализации без доп. развилок; `grill` — перед кодом нужен grill контракта и план; `decision` — в задаче есть открытые вопросы + grill.
- **Клиент (`client/`):** `none` — контракт API не меняется; `new` — новые эндпоинты/поля без поломки существующих; `breaking` — несовместимые изменения.

---

## 1. Блокеры: безопасность, доступ и целостность данных

| ID | Задача | Приоритет | Спека | Старт | Клиент | Зависимости |
|---|---|---|---|---|---|---|
| [0186](0186-enforce-chunked-max-content-length/proposal.md) | Закрыть обход лимита 2 МиБ (413) при Transfer-Encoding chunked | P1 | `false` | `auto` | `none` | — |
| [0187](0187-test-db-teardown-and-mutmut-e2e-filter/proposal.md) | Исправить teardown тестовой БД в conftest и разблокировать make mutate-e2e | P1 | `false` | `auto` | `none` | — |

---

## 2. Продуктовые фичи (Ядро платформы)

| ID | Задача | Приоритет | Спека | Старт | Клиент | Зависимости |
|---|---|---|---|---|---|---|
| [0193](0193-project-glossary/proposal.md) | Составить и утвердить единый глоссарий терминологии проекта | P1 | `false` | `decision` | `none` | — |
| [0175](0175-email-verification/proposal.md) | Добавить подтверждение email при регистрации и смене адреса | P1 | `true` | `grill` | `breaking` | — |
| [0176](0176-account-restoration/proposal.md) | Добавить восстановление мягко удалённого аккаунта | P2 | `true` | `grill` | `new` | — |
| [0177](0177-admin-and-owner-roles/proposal.md) | Добавить роли администратора и владельца сайта | P2 | `true` | `grill` | `new` | — |

---

## 3. Данные, схема БД и контракты API

*Открытых задач нет.*

---

## 4. Инфраструктура, деплой и контроль качества

| ID | Задача | Приоритет | Спека | Старт | Клиент | Зависимости |
|---|---|---|---|---|---|---|
| [0188](0188-fix-coverage-include-start-py/proposal.md) | Устранить конфликт source и include в coverage.py для учёта start.py | P2 | `false` | `auto` | `none` | — |
| [0189](0189-complete-import-linter-contracts/proposal.md) | Закрыть пробелы контрактов import-linter в pyproject.toml | P2 | `false` | `auto` | `none` | — |

---

## 5. Техдолг, тесты и документация

| ID | Задача | Приоритет | Спека | Старт | Клиент | Зависимости |
|---|---|---|---|---|---|---|
| [0190](0190-test-unescaped-quotes-non-finite-json/proposal.md) | Добавить unit-тесты _count_unescaped_quotes на экранированные слэши перед NaN и Infinity | P2 | `false` | `auto` | `none` | — |
| [0191](0191-test-feed-filter-equality-bounds/proposal.md) | Добавить тесты равенства границ lower_rating == upper_rating и lower_date == upper_date | P2 | `false` | `auto` | `none` | — |
| [0192](0192-sync-req-sys-002-openapi-spec/proposal.md) | Синхронизировать REQ-SYS-002 в specs/system.md с контрактом GET /openapi.json | P2 | `false` | `auto` | `none` | — |

---

## 6. Оптимизации (только по данным профайлера)

*Открытых задач нет.*

---

Закрытые задачи удаляются из `server/changes/` после синка `server/specs/` и `decisions/`; история изменений хранится в Git (см. [decisions/0033-spec-driven-workflow.md](../decisions/0033-spec-driven-workflow.md)).
