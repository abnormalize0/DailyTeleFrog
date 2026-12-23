---
id: 0025
title: Нативная валидация Pydantic v2 и отказ от кастомных схем в ответах OPTIONS
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, tests]
files: [server/src/api/schemas/, server/src/api/validation.py, server/src/api/text_rules.py, server/src/api/openapi.py, server/src/api/api.py, server/openapi.json, server/src/api/tests/test_native_pydantic_validation.py, server/src/api/tests/test_openapi.py, server/src/api/tests/test_cors.py, server/src/api/tests/test_shared.py, server/tests/helpers.py, server/tests/routes/test_cors.py]
date: 2026-12-08
updated: 2026-12-23
superseded_by:
supersedes: 0020
---

# 0025. Нативная валидация Pydantic v2 и отказ от кастомных схем в ответах `OPTIONS`

Заменяет [0020](0020-contract-first-openapi.md). Дополняет [0004](0004-rest-api.md) и [0011](0011-validation-422-and-pointer-detail.md), не отменяя их правила по URL, HTTP-кодам и Problem Details.

## Правило для агента
- Каждый API-метод описывает входные параметры и ответы нативными моделями Pydantic v2 (`src/api/schemas/`): ограничения задаются через `Field(min_length=..., max_length=..., pattern=..., ge=...)`, `Literal`/`Enum`, `Annotated` + `BeforeValidator`/`AfterValidator`, без `field_meta` и параллельного валидатора.
- Доменные правила без прямого аналога в JSON Schema 2020-12 (`max_bytes`, `not_blank`, `no_edge_whitespace`) документируются в OpenAPI стандартными расширениями `x-max-bytes`, `x-not-blank` и `x-no-edge-whitespace`; legacy-ключи (`allowed`, `structure`, `item_*`, `pattern_reason`, `max_items`) в `openapi.json` запрещены.
- JSON-тело и query-строка парсятся нативно (`strict=True`, `extra="forbid"`, запрет явного `null`, NUL/суррогатов, `NaN`/`Infinity` и глубины > `MAX_JSON_DEPTH`); `ValidationError` переводится в RFC 9457 (`400 /errors/bad-request`, `422 /errors/validation` с `errors: [{"pointer", "detail"}]`).
- Единственный машиночитаемый источник контрактов — `server/openapi.json` (`make openapi`) и `GET /openapi.json`. HTTP `OPTIONS` используется только для стандартного CORS preflight (Flask + `flask-cors`, пустое тело, без кастомного JSON).

## Контекст
После внедрения [0020](0020-contract-first-openapi.md) большая часть ограничений полей (`pattern`, `not_blank`, `max_bytes`, `max_items`, `item_min`, `item_max_length`, `item_not_blank`, `item_pattern`, `allowed`, `structure`) по-прежнему хранилась в нетипизированном `json_schema_extra` (`field_meta`) и проверялась ~650 строками самописного валидатора (`src/api/validation.py` + `src/api/text_rules.py`). Из-за этого:
- прямой `Model.model_validate(...)` обходил почти все ограничения;
- `field_type_name` поддерживала только 5 примитивов (`str`, `int`, `bool`, `dict`, `list`) и падала с `TypeError` на вложенных Pydantic-моделях, `Enum` и `Literal`, блокируя сложные схемы (`0005` черновики, `0003` сообщества, `0016` инлайн-комментарии);
- `src/api/api_info.py` перегружал HTTP `OPTIONS` (CORS preflight) кастомным JSON-описанием и тащил legacy-ключи в `server/openapi.json`.

## Решение
1. **Удаление `src/api/api_info.py`:** маршруты `OPTIONS` больше не отдают кастомный JSON-формат схем; `OPTIONS` обрабатывается стандартным механизмом Flask + `flask-cors` (статус `200`, пустое тело, заголовки `Allow` и CORS).
2. **Нативные схемы Pydantic v2 (`src/api/schemas/`):**
   - удалена утилита `field_meta`;
   - перечисления выражены через `Literal` / `Enum`, лимиты списков — через `Field(max_length=...)` и `list[Annotated[...]]` (исторический пример до [0028](0028-articles-feed-filters-and-cursor-pagination.md) — `indexes: list[Annotated[int, Field(ge=0)]]`), паттерны — через `Field(pattern=...)` с якорями `^...$`;
   - общие инварианты (запрет явного `null`, NUL/суррогатов, `NaN`/`Infinity`, глубины > `MAX_JSON_DEPTH`, строгое приведение `Enum` в `strict=True`) вынесены в базовый `_StrictInputModel`;
   - `not_blank`, `no_edge_whitespace`, `max_bytes` и однократная JSON-сериализация `dict`-полей (`body`/`preview` → `SerializedJson`) реализованы через `BeforeValidator`/`AfterValidator` + `ValidationInfo.context`, поэтому прямой `Model.model_validate(...)` применяет все правила.
3. **Тонкий маппер ошибок (`src/api/validation.py`):**
   - `validation.py` вызывает `model_cls.model_validate(...)` и переводит `pydantic.ValidationError` в RFC 9457 `[{"pointer", "detail"}]` с сохранением прежних человекочитаемых текстов (включая `PATTERN_REASONS`) и поддержкой вложенных моделей (RFC 6901 JSON Pointer `/block/text`, `/blocks/1/text`), `Enum` и `Literal`;
   - для элементов плоских списков примитивов (`tags`, `requested_data`, а также исторического `indexes` до [0028](0028-articles-feed-filters-and-cursor-pagination.md)) изначально сохранялся `pointer` уровня поля (`/tags`, `/requested_data`, исторически `/indexes`); пересмотрено в [0031](0031-list-item-json-pointer-index.md) на полный RFC 6901 с индексом (`/tags/1`, `/requested_data/0`).
4. **Чистый OpenAPI 3.1 (`server/openapi.json`):**
   - legacy-ключи `OPTIONS` полностью удалены;
   - `max_bytes`, `not_blank` и `no_edge_whitespace` отражены стандартными OpenAPI-расширениями `x-max-bytes`, `x-not-blank` и `x-no-edge-whitespace`;
   - e2e-хелпер `tests/helpers.py::check_endpoint_structure` переведён с `OPTIONS` на `GET /openapi.json`.

## Почему
- **Настоящий единый источник правды:** любая Pydantic-модель одинаково валидирует данные и в HTTP-маршрутах, и при прямом вызове `Model.model_validate(...)`, и генерирует корректный JSON Schema 2020-12.
- **Разблокировка сложных схем:** поддержка вложенных моделей, `Enum` и `Literal` без ручного разбора аннотаций.
- **Стандартный HTTP `OPTIONS`:** отсутствие конфликта с CORS preflight и экономия ~400 строк самописного валидатора и генератора `OPTIONS`.

## Последствия
- **Бэкенд:** удалены `src/api/api_info.py`, `src/api/tests/test_api_info.py` и `field_meta`. Новые схемы используют только нативный Pydantic v2; после изменения контракта запускается `make openapi`.
- **Клиент (breaking change для legacy `OPTIONS`):** `OPTIONS <endpoint>` больше не возвращает JSON-описание параметров (тело пустое, заголовки стандартного CORS preflight). Для описания контрактов и генерации типов клиент использует `server/openapi.json` или `GET /openapi.json`. Формат ответов, кодов ошибок RFC 9457 и текстов `errors[].detail` полностью обратно совместим.

## Что осталось сделать
- [x] Удалить `src/api/api_info.py` и `src/api/tests/test_api_info.py`, проверить CORS preflight на всех маршрутах.
- [x] Перевести все схемы в `src/api/schemas/` и `src/api/validation.py` на нативный Pydantic v2 с поддержкой вложенных моделей, `Enum` и `Literal`.
- [x] Перегенерировать `server/openapi.json` без legacy-ключей (с `x-max-bytes` / `x-not-blank`).
- [x] Перевести `tests/helpers.py::check_endpoint_structure` на `GET /openapi.json` и обновить `quality/verify.sh` и документацию.

## Условия пересмотра
- Переход на индекс ошибочного элемента в `pointer` для плоских списков примитивов (`/tags/1` вместо `/tags`) выполнен в [0031](0031-list-item-json-pointer-index.md).
