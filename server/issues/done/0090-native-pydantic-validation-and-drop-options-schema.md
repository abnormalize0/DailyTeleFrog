---
id: 0090
title: Удалить legacy-схемы OPTIONS и перевести валидацию API на нативный Pydantic v2
areas: [api, tests]
date: 2026-12-08
---

# 0090. Удалить legacy-схемы `OPTIONS` и перевести валидацию API на нативный Pydantic v2

## Задача
Убрать устаревший кастомный формат описания схем в `OPTIONS`-ответах (`src/api/api_info.py`) в пользу единого OpenAPI 3.1 (`server/openapi.json` и `GET /openapi.json`) и заменить самописный слой валидации поверх `json_schema_extra` (`src/api/validation.py`) на нативную валидацию Pydantic v2.

## Что известно
- Сейчас по `decisions/0020-contract-first-openapi.md` Pydantic v2 объявлен единым источником правды, но фактически почти все ограничения (`pattern`, `not_blank`, `max_bytes`, `max_items`, `item_min`, `item_max_length`, `item_not_blank`, `item_pattern`, `allowed`, `structure`) хранятся в нетипизированном `json_schema_extra` (`field_meta` в `src/api/schemas/base.py`), который Pydantic в рантайме игнорирует.
- Из-за этого в `src/api/validation.py` + `src/api/text_rules.py` поддерживается ~650 строк параллельного валидатора:
  - прямой `Model.model_validate(...)` обходит почти все правила и проверяет их только через `parse_body`/`parse_query`;
  - `validation.py::field_type_name` захардкожена на 5 примитивов (`str`, `int`, `bool`, `dict`, `list`) и падает с `TypeError` на вложенных Pydantic-моделях, `Enum` и `Literal`, что блокирует будущие схемы (`0005` черновики, `0003` сообщества, `0016` инлайн-комментарии);
  - `src/api/api_info.py` перегружает HTTP `OPTIONS` (CORS preflight) отдачей кастомного JSON-формата схем и вынуждает тащить нестандартные ключи (`pattern_reason`, `structure`, `item_min`, `allowed`) в `openapi.json`.
- В e2e-тестах `tests/helpers.py::check_endpoint_structure` и `src/api/tests/test_api_info.py` сейчас привязаны к старым `OPTIONS`-ответам — их нужно перевести на проверку через OpenAPI-спецификацию (потребует согласования `ALLOW_TEST_CHANGES_PATHS` и правок `quality/verify.sh` через `ALLOW_PROTECTED_PATHS`).
- Перед реализацией провести короткий grill: точный формат ошибок RFC 9457 (`pointer`/`detail`, `400` vs `422`), поведение `OPTIONS` для CORS preflight (`204`/стандартный Flask-CORS без кастомного JSON-тела), сохранение защиты от `RecursionError`, `NaN`/`Infinity`, NUL/суррогатов и однократной JSON-сериализации (`SerializedJson`), перенос `check_endpoint_structure` на OpenAPI.

## Готово, когда
- Решение оформлено обновлением или заменой `decisions/0020-contract-first-openapi.md` (с описанием изменений для клиента: отказ от кастомных JSON-ответов `OPTIONS` в пользу `GET /openapi.json` / `server/openapi.json`).
- Удалён `src/api/api_info.py` (и регистрация кастомных `OPTIONS`-маршрутов); CORS preflight (`OPTIONS`) корректно работает для всех маршрутов и методов (`tests/routes/test_cors.py`).
- Все схемы в `src/api/schemas/` выражают ограничения нативными средствами Pydantic v2 (`Field(pattern=..., min_length=..., max_length=..., ge=...)`, `Literal`/`Enum`, `Annotated` + `AfterValidator`/`BeforeValidator`), прямой `Model.model_validate(...)` применяет все правила, а валидатор поддерживает вложенные модели, `Enum` и `Literal`.
- Сохранён контракт RFC 9457 (`400 /errors/bad-request`, `422 /errors/validation` с `errors: [{"pointer", "detail"}]`), строгий режим без неявных приведений в JSON, запрет дубликатов скалярных query-параметров, защита от `NaN`/`Infinity`, NUL/суррогатов и глубокой вложенности, а также однократная сериализация `body`/`preview`.
- Перегенерирован `server/openapi.json` (`make openapi`) с чистым JSON Schema 2020-12 без legacy-ключей `OPTIONS`; тесты (`test_openapi.py`, `test_cors.py`, `tests/helpers.py`) обновлены.
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0090-native-pydantic-validation-and-drop-options-schema`
- **Что сделано:**
  - Удалены `src/api/api_info.py`, `src/api/tests/test_api_info.py`, `registry.contracts_by_path` и `field_meta`; `OPTIONS` обрабатывается стандартным Flask + `flask-cors` (пустое тело, без кастомного JSON).
  - Все схемы в `src/api/schemas/` переведены на нативный Pydantic v2 (`Field(min_length=..., max_length=..., pattern=..., ge=...)`, `Literal`, `Annotated` + `BeforeValidator`/`AfterValidator`, `_StrictInputModel` с запретом `null`, NUL/суррогатов, `NaN`/`Infinity`, глубины > `MAX_JSON_DEPTH` и строгим приведением `Enum`); `make_json_object_validator` сохраняет однократную JSON-сериализацию `body`/`preview` через `ValidationInfo.context`.
  - `src/api/validation.py` и `src/api/text_rules.py` очищены от параллельного валидатора; добавлен маппер `ValidationError -> RFC 9457` с поддержкой вложенных Pydantic-моделей (RFC 6901), `Enum` и `Literal` и сохранением прежних текстов `detail`.
  - Перегенерирован `server/openapi.json` без legacy-ключей `OPTIONS` (доменные `max_bytes`/`not_blank` вынесены в стандартные расширения `x-max-bytes`/`x-not-blank`).
  - `tests/helpers.py::check_endpoint_structure`, `tests/routes/test_articles.py`, `tests/routes/test_articles_data.py`, `tests/routes/test_cors.py`, `src/api/tests/test_shared.py`, `src/api/tests/test_openapi.py`, `src/api/tests/test_cors.py` и `quality/verify.sh` переведены на OpenAPI 3.1; добавлены unit-тесты `src/api/tests/test_native_pydantic_validation.py`.
  - Создан ADR `decisions/0025-native-pydantic-and-drop-options-schema.md` (`supersedes: 0020`), `decisions/0020-contract-first-openapi.md` переведён в `superseded`, синхронизированы `AGENTS.md`, `README.md`, `dailytelefrog-new-api-method/SKILL.md`.
- **Причины и решения:**
  - В `Annotated[str, Field(...), BeforeValidator(...)]` `Field(...)` ставится перед `BeforeValidator`, чтобы ограничения `pattern`/`max_length` применялись к `str` и попадали в JSON Schema 2020-12, при этом `BeforeValidator` всё равно выполняется до них и сохраняет приоритет `not_blank` над `pattern`.
  - Для элементов плоских списков примитивов (`/tags`, `/indexes`, `/requested_data`) сохранён `pointer` уровня поля ради 100% обратной совместимости с существующими e2e-тестами и клиентским контрактом, а для вложенных моделей используется полный RFC 6901 JSON Pointer (`/block/text`, `/blocks/1/text`).
  - При появлении в будущих схемах полей `list[Enum]`, `list[dict/list]` без `StrictBodyModel` или скалярных `float` стоит учесть 3 `MINOR`-замечания из `issues/REJECT_LOG.md` (запись `0090`).
