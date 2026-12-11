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
