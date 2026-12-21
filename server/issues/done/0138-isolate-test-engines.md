---
id: 0138
title: Изолировать глобальное состояние Engine между тестами
areas: [tests, db]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-020]
---

# 0138. Изолировать глобальное состояние Engine между тестами

## Цель

Восстанавливать исходное состояние `shared._engine` и освобождать временные ресурсы после тестов.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-020.

`src/api/tests/test_api_health.py:18,30–35` и `test_article_serialization.py:95` вызывают `shared.init_db`, который заменяет прежний Engine и освобождает его пул. В `test_wsgi.py` уже есть пример изоляции.

## Инварианты

После теста состояние общего Engine соответствует исходному, временные пулы освобождаются и соседние тесты не зависят от порядка запуска.

## Первопричина

`shared.init_db` заменяет глобальный Engine и освобождает прежний пул. Прямые вызовы в тестах без изоляции затрагивают соседние сценарии.

## Область изменений

`test_api_health.py`, `test_article_serialization.py`, `test_wsgi.py`, `test_engine_init.py` внутри `src/api/tests/` и обе фикстуры `db_engine`. Сверить ADR 0010.

## Ограничения

Не менять жизненный цикл production Engine ради тестов. Использовать настоящую MySQL и существующие схемы восстановления состояния.

## Критерии приёмки

- [x] AC-01 (AUD-020). При начальном None и существующем Engine исходное значение восстановлено после успеха и исключения. Прежний пул не уничтожен, временный освобождён.
- [x] AC-02 (AUD-020). При любом порядке тестов проверки health 200 и 503 сохраняются. Сессионные пулы освобождаются после использования.

## Проверочные сценарии

- AC-01. Сохранить ссылку на исходный Engine и его пул, выполнить изолированную инициализацию и проверить идентичность после выхода. Повторить с исключением и пустым исходным значением.
- AC-02. Выполнить тесты health и сериализации в обоих порядках. Проверить завершение сессионных фикстур unit и e2e.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0138-isolate-test-engines`.
- **Что сделано** — добавлен общий контекстный менеджер `isolated_shared_engine(url=None)` в `src/api/tests/engine_isolation.py`; переведены `src/api/tests/test_api_health.py` (оба теста `/health`), `src/api/tests/test_article_serialization.py` (`test_post_article_serializes_body_and_preview_once`), `src/api/tests/test_wsgi.py` (`wsgi_module`) и `src/api/tests/test_engine_init.py` (`api_shared`) на единый механизм изоляции `shared._engine`; сессионные фикстуры `db_engine` в `src/conftest.py` и `tests/conftest.py` переведены на генераторы с `yield engine` и `finally: engine.dispose()`; обновлены 5 прямых вызовов `inspect.unwrap(...db_engine)` в `src/tests/test_db_guard.py` и `tests/routes/test_db_guard_e2e.py`; добавлены тесты восстановления `None`/существующего Engine при успехе и исключении, сохранения прежнего пула, порядка запуска health/сериализации и teardown обеих сессионных фикстур `db_engine`.
- **Причины и решения** — `shared.init_db(url)` в продакшн-коде заменяет глобальный `_engine` и вызывает `dispose()` у предыдущего, поэтому прямые вызовы в тестах без предварительного сброса `_engine = None` и `finally`-восстановления уничтожали чужой пул и оставляли временные пулы открытыми. Размещение `isolated_shared_engine` в `src/api/tests/engine_isolation.py` (а не в `src/tests/helpers.py`) сохраняет границы `import-linter` (DB-тесты не тянут `src.api.shared`) и исключение файла из продакшн-образа `code_server:1.0` (см. `decisions/0010-unit-tests.md`). Жизненный цикл production Engine не изменён.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/api/tests/test_engine_init.py::test_isolated_shared_engine_restores_none_on_success_and_exception` и `test_isolated_shared_engine_preserves_existing_engine_and_pool` (успех и `RuntimeError` для исходных `None` и реального MySQL Engine; проверка идентичности `shared._engine`, сохранности `initial_engine.pool` без события `engine_disposed`, работоспособности `SELECT 1` на прежнем Engine и освобождения временного пула через `engine_disposed` и замену `pool`) — PASSED в полном `make test` (`721` unit + `150` e2e). | PASS |
| AC-02 | `src/api/tests/test_engine_init.py::test_health_and_serialization_preserve_shared_engine_in_both_orders[False|True]`, отдельные прогоны `pytest` в обоих порядках (`test_api_health.py test_article_serialization.py` и `test_article_serialization.py test_api_health.py::...503 ...200` — по `7 passed`), а также `src/tests/test_db_guard.py::test_unit_db_engine_fixture_disposes_pool_on_teardown` и `tests/routes/test_db_guard_e2e.py::test_e2e_db_engine_fixture_disposes_pool_on_teardown` (проверка `isgeneratorfunction`, `engine_disposed` и смены `pool` на `close()`) — все PASSED в полном `make test`. | PASS |

**Проверенные аналогичные места** — `src/api/tests/test_wsgi.py` (переведён на `isolated_shared_engine()` с сохранением восстановления CORS и логгера), `src/db/tests/test_db_health.py` (локальный `create_engine` уже закрывается в `finally: broken_engine.dispose()`), вызовы `db_engine.execution_options(...)` в `src/api/tests/test_shared.py`, `src/db/tests/test_reactions.py` и `src/tests/test_*.py` (разделяют пул с `db_engine` и освобождаются вместе с ним), остальные тесты с `shared.app.test_client()` (`test_cors.py`, `test_decorators.py`, `test_int_bounds_and_path_validation.py`, `test_openapi.py`, `test_shared.py`) не вызывают `init_db` и не меняют `shared._engine`.
