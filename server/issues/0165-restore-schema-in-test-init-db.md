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

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-014`.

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

- [ ] AC-01 (AUD-20261221-0456784-014). В `test_init_db_schema_creates_tables_idempotently` перед `drop_all` вызывается `assert_safe_test_engine(db_engine)`, а тело теста обёрнуто в `try ... finally: reset_test_schema(db_engine)`.
- [ ] AC-02 (AUD-20261221-0456784-014). Проверены все остальные вызовы `drop_all` в репозитории — ни один не оставляет сессионный `db_engine` без `finally`-восстановления схемы.

## Проверочные сценарии

- AC-01. Проверить запуск `pytest src/db/tests/test_init_db.py src/db/tests/test_scheme.py -v` и убедиться (в т.ч. при тестовой ошибке внутри `try`), что `finally` восстанавливает все таблицы.
- AC-02. `grep -rn "drop_all" src/ tests/` подтверждает защиту всех мест вызова.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.
