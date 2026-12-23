---
id: 0165
title: Гарантировать восстановление схемы в test_init_db_schema_creates_tables_idempotently
areas: [db, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-014]
---

# 0165. Гарантировать восстановление схемы в `test_init_db_schema_creates_tables_idempotently`

## Цель

Изолировать разрушительный `drop_all(db_engine)` в `src/db/tests/test_init_db.py` с помощью `assert_safe_test_engine` и `try/finally: reset_test_schema(db_engine)`, чтобы сбой этого теста не ронял каскадом все последующие unit-тесты сессии.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-014`.

`src/db/tests/test_init_db.py:24-35`. Тест вызывает `scheme.Base.metadata.drop_all(db_engine)` напрямую на сессионном `db_engine` (`scope="session"` в `src/conftest.py:25`) без `try ... finally: reset_test_schema(db_engine)`. Если `init_db.init_db_schema(db_engine)` упадёт после `drop_all`, база останется пустой, и все оставшиеся unit-тесты в прогоне упадут с `Table '...' doesn't exist`.

## Инварианты

Любой unit-тест, изменяющий или удаляющий таблицы общего `db_engine`, проверяет защиту движка (`assert_safe_test_engine`) и гарантированно восстанавливает схему через `reset_test_schema(db_engine)` в блоке `finally` (как в `test_canonical_reaction_types.py` и `test_canonical_relation_types.py`).

## Первопричина

Тест был написан в `0091` до появления единого хелпера `src/tests/db_guard.py::reset_test_schema` (`0121`) и не был переведён на паттерн `try/finally`.

## Область изменений

- `src/db/tests/test_init_db.py:24-35`.
- Сверка всех остальных вызовов `drop_all` в `src/` и `tests/`.

## Ограничения

- Правка существующего теста требует явного согласования `ALLOW_TEST_CHANGES_PATHS`.
- Сохранить проверяемый сценарий (пустая БД → первое создание таблиц → идемпотентный повторный вызов).

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-014). В `test_init_db_schema_creates_tables_idempotently` перед `drop_all` вызывается `assert_safe_test_engine(db_engine)`, а тело теста обёрнуто в `try ... finally: reset_test_schema(db_engine)`.
- [x] AC-02 (AUD-20261221-0456784-014). Проверены все остальные вызовы `drop_all` в репозитории — ни один не оставляет сессионный `db_engine` без `finally`-восстановления схемы.

## Проверочные сценарии

- AC-01. Проверить запуск `pytest src/db/tests/test_init_db.py src/db/tests/test_scheme.py -v` и убедиться (в т.ч. при тестовой ошибке внутри `try`), что `finally` восстанавливает все таблицы.
- AC-02. `grep -rn "drop_all" src/ tests/` подтверждает защиту всех мест вызова.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.

## Итог

- **Ветка** — `issue-0165-restore-schema-in-test-init-db`.
- **Что сделано** — по явному согласованию `ALLOW_TEST_CHANGES_PATHS="src/db/tests/test_init_db.py"` обновлён `src/db/tests/test_init_db.py`:
  - в `test_init_db_schema_creates_tables_idempotently` перед `scheme.Base.metadata.drop_all(db_engine)` добавлен вызов `assert_safe_test_engine(db_engine)`, а тело теста (очистка схемы и оба вызова `init_db.init_db_schema(db_engine)`) обёрнуто в `try ... finally: reset_test_schema(db_engine)` с сохранением исходного сценария;
  - добавлен негативный тест `test_init_db_schema_test_restores_tables_after_failure` (одноразовый `before_cursor_execute` на первый `CREATE TABLE`), подтверждающий восстановление всех таблиц в `finally` после сбоя `init_db_schema`;
  - добавлен негативный тест `test_init_db_schema_test_refuses_unsafe_engine_before_drop`, подтверждающий отказ `assert_safe_test_engine` до `drop_all` и сохранность данных при совпадении цели с `MVP_DB_URL_PRODUCTION`.
- **Причины и решения** — тест был написан до внедрения `src/tests/db_guard.py::reset_test_schema` и выполнял `drop_all` напрямую на сессионном `db_engine`, из-за чего сбой `init_db_schema` оставлял БД пустой для остальных unit-тестов. Вызов `assert_safe_test_engine(db_engine)` вынесен до `try`, чтобы отказ защиты не маскировался повторным исключением в `finally`. Ревьюер пропущен по критерию `AGENTS.md` п. 9 (82 изменённые строки в 1 тестовом файле без изменений схемы БД, Auth и API-контракта).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (`AUD-20261221-0456784-014`) | `src/db/tests/test_init_db.py`: Red-фаза подтвердила оба падения (`AssertionError: ... issubset(set())` и `DID NOT RAISE RuntimeError`), после правки `pytest src/db/tests/test_init_db.py src/db/tests/test_scheme.py -v` (`12 passed`), `ALLOW_TEST_CHANGES_PATHS="src/db/tests/test_init_db.py" make verify` (`GUARD PASSED`, `87 passed`, `QUALITY GATE PASSED`) и полный `make test` (`902 passed` unit + `159 passed` e2e = `1061 passed`). | PASS |
| AC-02 (`AUD-20261221-0456784-014`) | `grep -rn "drop_all" src/ tests/ --exclude-dir=__pycache__` показал только два кодовых вызова: `src/tests/db_guard.py:403` (внутри `reset_test_schema`, защищено `assert_safe_test_engine` + немедленный `create_all`) и `src/db/tests/test_init_db.py:38` (защищено в этой задаче). | PASS |

**Проверенные аналогичные места**
- `src/tests/db_guard.py:388-404` (`reset_test_schema`) — проверяет `assert_safe_test_engine` и сразу пересоздаёт таблицы (`drop_all` + `create_all`).
- `src/conftest.py` (`db_engine`, `commit_rows`) и `tests/conftest.py` (`db_engine`, `server`) — используют `create_guarded_test_engine` и `reset_test_schema`.
- `src/db/tests/test_canonical_reaction_types.py:249-367` и `src/db/tests/test_canonical_relation_types.py:296-501` — выполняют `ALTER TABLE` на `db_engine` внутри `try ... finally: reset_test_schema(db_engine)`.
