---
id: 0101
title: Усилить контрактные тесты OpenAPI и добавить connect_timeout и HEALTHCHECK
areas: [api, deploy, tests]
date: 2026-12-11
---

# 0101. Усилить контрактные тесты OpenAPI и добавить `connect_timeout` и `HEALTHCHECK`

## Задача
Закрыть слепые зоны контрактного тестирования OpenAPI (`test_openapi.py`, `openapi.py`, `tests/helpers.py`) и повысить устойчивость подключения к БД и контейнеров (`connect_timeout` в `init_db`, `HEALTHCHECK` в Dockerfile и проверка `/health` в `make run`).

## Что известно
- В `src/api/tests/test_openapi.py` нет проверки паритета `shared.app.url_map` ↔ `registry.get_contracts()` и уникальности `operationId` (`registry.py:41-48` проверяет только дубликат `(path, method)`).
- В `src/api/openapi.py::_build_query_parameters` (строка 164) 5 query-моделей (`ArticlesDataGetQuery`, `ArticlesGetQuery`, `CommentsDataGetQuery`, `TagsRelationQuery`, `UsersMeGetQuery`) регистрируются в `components/schemas`, хотя параметры инлайнятся в `paths` и ни одна `$ref` на них не ссылается.
- В `tests/helpers.py`:
  - `check_endpoint_structure` (`_json_schema_to_field`, строки 576–609) не проверяет скалярные `minimum`/`maximum` (например, `limit` в `GET /articles`).
  - `ERROR_CODES` (строки 26–35) не содержит `"service-unavailable": 503`.
- В `src/api/shared.py::init_db` (строки 144–149) `create_engine` не задаёт `connect_args={"connect_timeout": ...}`: при недоступном/blackholed хосте MySQL TCP-таймаут ОС (60–127 с) превышает `--timeout 30` Gunicorn, и воркер убивается по `SIGKILL` вместо `503` на `GET /health`.
- В `deployment/code_server.dockerfile` и `deployment/code_mysql.dockerfile` нет `HEALTHCHECK`, а `make run` не проверяет `GET /health` после старта контейнера `server`.
- Правка `Makefile` и `tests/helpers.py` требует согласования `ALLOW_PROTECTED_PATHS` / `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- `registry.register_contract` проверяет уникальность `operationId`, а `test_openapi.py` проверяет паритет `app.url_map` ↔ `registry.get_contracts()`, отсутствие неиспользуемых схем в `components/schemas` и DB-nullability для всех response-моделей.
- Из `openapi.json` убраны 5 неиспользуемых query-схем (`make openapi`).
- В `tests/helpers.py` добавлены `"service-unavailable": 503` и проверка скалярных `minimum`/`maximum` в `check_endpoint_structure`.
- В `shared.init_db` добавлен `connect_args={"connect_timeout": ...}` (меньше `--timeout` Gunicorn), в Dockerfiles добавлен `HEALTHCHECK`, а `make run` проверяет готовность `GET /health`.
- `make verify` и полный `make test` проходят.

## Итог

- **Ветка:** `issue-0101-strengthen-openapi-tests-and-db-connect-timeout`
- **Что сделано:**
  - В `src/api/registry.py::register_contract` добавлена проверка уникальности `operation_id` через `_OPERATION_IDS`.
  - В `src/api/openapi.py::_build_query_parameters` убрана регистрация корневой query-модели в `components/schemas`; перегенерирован `openapi.json` (`make openapi`) без 5 висячих query-схем (`ArticlesDataGetQuery`, `ArticlesGetQuery`, `CommentsDataGetQuery`, `TagsRelationQuery`, `UsersMeGetQuery`).
  - В `src/api/tests/test_openapi.py` добавлены тесты на паритет `app.url_map` ↔ `registry.get_contracts()`, уникальность `operation_id` (включая негативный тест на дубликат), отсутствие неиспользуемых схем в `components/schemas` и DB-nullability для всех response-моделей; в `src/api/tests/test_int_bounds_and_path_validation.py` и `src/api/tests/test_tag_edge_whitespace.py` чтение query-схем переведено на инлайненные `paths[...]["parameters"]`.
  - В `tests/helpers.py` добавлены `"service-unavailable": 503` в `ERROR_CODES` и проверка скалярных `minimum`/`maximum` в `_json_schema_to_field` / `_check_field_rules`.
  - В `src/api/shared.py::init_db` добавлен `connect_args={"connect_timeout": DB_CONNECT_TIMEOUT_S}` (`5` с < `--timeout 30` Gunicorn) и тест `test_init_db_sets_connect_timeout` в `src/api/tests/test_engine_init.py`.
  - В `deployment/code_server.dockerfile` (stage `prod`) и `deployment/code_mysql.dockerfile` добавлены инструкции `HEALTHCHECK`; в `Makefile` (`make run`) добавлено ожидание готовности `GET /health` до 30 с.
- **Причины и решения:**
  - Query-модели инлайнятся в `paths[...]["parameters"]`, поэтому их регистрация в `components/schemas` оставляла висячие схемы без `$ref`; при этом `_rewrite_defs_refs` сохранён, чтобы вложенные `$defs` (если появятся) всё равно корректно переносились в `components/schemas`.
  - `DB_CONNECT_TIMEOUT_S = 5` гарантирует, что при недоступном/blackholed хосте БД воркер успевает вернуть `503 /errors/service-unavailable` на `GET /health`, а не падает по `SIGKILL` через 30 с.
  - В `HEALTHCHECK` сервера и в `make run` используется встроенный `python3` (`urllib.request.urlopen`), чтобы не добавлять `curl`/`wget` в минимальный `prod`-образ и не зависеть от утилит хоста.
  - Правки `Makefile`, `tests/helpers.py`, `src/api/tests/test_int_bounds_and_path_validation.py` и `src/api/tests/test_tag_edge_whitespace.py` выполнены по явному согласованию (`ALLOW_PROTECTED_PATHS` / `ALLOW_TEST_CHANGES_PATHS`).
