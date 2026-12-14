---
id: 0113
title: Устранить утечки Engine в тестах и сломанный SQLite-фолбэк в test_wsgi.py
areas: [tests, db, api]
date: 2026-12-14
---

# 0113. Устранить утечки `Engine` в тестах и сломанный SQLite-фолбэк в `test_wsgi.py`

## Задача
Закрыть утечки пулов `Engine` и загрязнение глобального `shared._engine` в unit-тестах и session-фикстурах `db_engine`, а также убрать сломанный фолбэк `sqlite:///:memory:` из `src/api/tests/test_wsgi.py`, нарушающий `decisions/0010-unit-tests.md` и несовместимый с `connect_timeout` в `shared.init_db`.

## Что известно
- **Утечки `Engine` и загрязнение `shared._engine`:**
  - `src/api/tests/test_api_health.py:18, 30, 35` (`test_health_route_returns_200_with_live_db`, `test_health_route_returns_503_when_db_unavailable`) и `src/api/tests/test_article_serialization.py:95` (`test_post_article_serializes_body_and_preview_once`) вызывают `shared.init_db(...)` напрямую, не сохраняя/не восстанавливая прежний `shared._engine` и не вызывая `.dispose()` на созданном `Engine` (в `test_api_health.py:35` блок `finally` создаёт ещё один новый `Engine` и оставляет его в глобальной переменной). В `test_engine_init.py:18-29` и `test_wsgi.py:19-44` та же задача уже решена через фикстуру с `restore` + `dispose()`.
  - Session-фикстуры `db_engine` в `src/conftest.py:26-44` и `tests/conftest.py:71-85` возвращают `engine` через `return` вместо `yield engine` + `finally: engine.dispose()`, оставляя открытые пулы до завершения процесса Python.
- **Сломанный SQLite-фолбэк в `src/api/tests/test_wsgi.py:52-55, 91-94`:**
  - Оба теста (`test_create_app_test_mode_initializes_db_cors_and_logger` и `test_create_app_empty_cors_origins_is_fail_closed`) подставляют `os.getenv("MVP_DB_URL_TEST", "sqlite:///:memory:")`, что противоречит `decisions/0010-unit-tests.md`.
  - После добавления `connect_args={"connect_timeout": DB_CONNECT_TIMEOUT_S}` в `src/api/shared.py:196` (задача `0101`) такой SQLite-engine неработоспособен: при первом соединении (`SELECT 1`) драйвер `sqlite3.Connection` падает с `TypeError: 'connect_timeout' is an invalid keyword argument for Connection()`. Тесты не падали только из-за ленивого открытия соединений SQLAlchemy (обращаются к `/openapi.json` и `OPTIONS /users`).
- Правка `src/conftest.py`, `tests/conftest.py` и существующих unit-тестов потребует согласования `ALLOW_PROTECTED_PATHS` и `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- `src/api/tests/test_api_health.py` и `src/api/tests/test_article_serialization.py` восстанавливают прежний `shared._engine` и вызывают `.dispose()` для временного `Engine` (через общую фикстуру или хелпер без дублирования).
- `src/conftest.py::db_engine` и `tests/conftest.py::db_engine` освобождают пул через `yield engine` + `finally: engine.dispose()`.
- В `src/api/tests/test_wsgi.py` удалён фолбэк `"sqlite:///:memory:"`: используется валидный MySQL URL (`mysql://...`, без SQLite, при необходимости с реальным `db_engine` или фиктивным `mysql://` URL, проверяющим корректный `connect_timeout` без попытки подключения там, где БД не требуется).
- `make verify` (с согласованными белыми списками) и полный `make test` проходят.
