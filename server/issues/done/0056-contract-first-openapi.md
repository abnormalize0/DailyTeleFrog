---
id: 0056
title: Перевести REST API на подход Contract-First (типизированные схемы + автогенерация OpenAPI)
areas: [api, tests]
date: 2026-11-30
---

# 0056. Перевести REST API на подход Contract-First (типизированные схемы + автогенерация OpenAPI)

## Проблема
Контракты REST API дублируются вручную между маршрутами `src/api/routes/`, докстрингами, словарями и `OPTIONS`-обработчиками `src/api/api_info.py`, а также клиентским кодом. При этом `api_info.py` описывает только входные параметры и не фиксирует структуры ответов, что создаёт риск рассинхрона и не даёт машиночитаемой спецификации `openapi.json` для автогенерации типов клиента.

## Желаемое поведение
- Единым источником правды для входов и выходов всех API-методов являются типизированные схемы Pydantic v2 (`src/api/schemas/`) и реестр контрактов (`src/api/registry.py`) — см. [ADR 0020](../decisions/0020-contract-first-openapi.md).
- JSON-тело парсится в строгом режиме (`strict=True`, `extra="forbid"`), query-строка — через явный парсер типов из строк с запретом дубликатов скалярных параметров.
- Успешные JSON-ответы в маршрутах сериализуются через Pydantic-модели ответов (`model_dump`), а ошибки валидации возвращаются строго в формате RFC 9457 (`400 /errors/bad-request`, `422 /errors/validation` с `errors: [{"pointer", "detail"}]`) с сохранением существующих текстов ошибок.
- `src/api/api_info.py` больше не содержит ручных списков маршрутов и полей: ответы `OPTIONS` автогенерируются из единого реестра схем.
- `server/openapi.json` генерируется командой `make openapi`, копируется в Docker-образ, отдаётся на `GET /openapi.json` (с парным e2e-тестом) и проверяется на отсутствие дрейфа, детерминированность сериализации и валидность `$ref` в `make verify` и `make test-unit`.

## Этапы реализации
1. Зафиксировать [ADR 0020](../decisions/0020-contract-first-openapi.md) и добавить `pydantic` в `deployment/requirements.txt` и `deployment/requirements-dev.txt`.
2. Реализовать `src/api/schemas/`, `src/api/validation.py` (единый валидатор без дубля в `shared.py`), `src/api/registry.py` и `src/api/openapi.py`.
3. Перевести все 26 операций в `src/api/routes/` на типизированные схемы запросов и ответов, добавить `GET /openapi.json` и автогенерацию `OPTIONS` в `src/api/api_info.py`.
4. Добавить unit-тест дрейфа `src/api/tests/test_openapi.py` (в `make verify` и `make test-unit`) и e2e-тест `tests/routes/test_openapi.py`.
5. Обновить `ARCH_INVARIANTS.md`, `README.md` и скилл `dailytelefrog-new-api-method`.

## Готово, когда
- Все 26 операций и `GET /openapi.json` используют Pydantic v2 модели запросов/ответов и зарегистрированы в `registry.py`.
- `server/openapi.json` актуален, детерминирован и не имеет битых `$ref`.
- `make verify` и полный `make test` (unit + e2e) проходят без ошибок и новых записей в `quality/quality_baseline.json`.
- Пройдено независимое ревью (`dailytelefrog-self-review`).

## Итог

- Внедрён подход Contract-First на базе Pydantic v2: типизированные схемы запросов и ответов вынесены в `src/api/schemas/`, декларативные контракты маршрутов — в `src/api/registry.py`, единый строгий разбор/валидация (`strict=True`, `extra="forbid"`, явный query-парсер и RFC 9457 маппер ошибок) — в `src/api/validation.py` и `src/api/text_rules.py`.
- Все 26 операций в `src/api/routes/` переведены на типизированные модели запросов и сериализацию успешных ответов через сами Pydantic-модели (`model_dump`), а `src/api/api_info.py` переведён на автогенерацию `OPTIONS`-маршрутов и проекций из единого реестра.
- Добавлены генератор `src/api/openapi.py` (`make openapi`), артефакт `server/openapi.json` (с `COPY` в `code_server.dockerfile`), эндпоинт `GET /openapi.json` (`src/api/routes/openapi.py`) и детерминированный тест дрейфа/валидности `$ref`/RFC 9457 (`src/api/tests/test_openapi.py`), включённый в `quality/verify.sh`.
- Принято решение [ADR 0020](../decisions/0020-contract-first-openapi.md), синхронизированы `ARCH_INVARIANTS.md`, `README.md`, `issues/ROADMAP.md` и скилл `dailytelefrog-new-api-method`.
- При возврате к API-задачам из Этапа 5 (`0026`, `0015`, `0046`) и клиенту: после изменения схем/роутов обязательно запускать `make openapi` для обновления `server/openapi.json`.
