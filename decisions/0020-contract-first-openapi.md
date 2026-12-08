---
id: 0020
title: Contract-First REST API — типизированные схемы Pydantic v2 и автогенерация OpenAPI 3.1
status: superseded
implementation: n/a
scope: [backend, frontend]
areas: [api, tests]
files: [server/src/api/schemas/, server/src/api/validation.py, server/src/api/registry.py, server/src/api/openapi.py, server/src/api/api_info.py, server/src/api/shared.py, server/src/api/routes/, server/openapi.json, server/src/api/tests/test_openapi.py, server/tests/routes/test_openapi.py]
date: 2026-11-30
updated: 2026-12-08
superseded_by: 0025
supersedes:
---

# 0020. Contract-First REST API — типизированные схемы Pydantic v2 и автогенерация OpenAPI 3.1

Дополняет [0004](0004-rest-api.md) и [0011](0011-validation-422-and-pointer-detail.md), не отменяя их правила по URL, HTTP-кодам и Problem Details.

## Правило для агента
- Каждый API-метод описывает входные параметры и ответы типизированными моделями Pydantic v2 (`src/api/schemas/`) и регистрирует контракт в `src/api/registry.py`.
- JSON-тело парсится в строгом режиме (`strict=True`, `extra="forbid"`), query-строка — через явный парсер типов из строк с запретом дубликатов скалярных параметров.
- Успешные JSON-ответы в маршрутах собираются и сериализуются через сами Pydantic-модели ответов (`model_dump(mode="json")`), а не ручными словарями в обход `RouteContract`.
- Ошибки валидации схем всегда преобразуются в RFC 9457 (`400 /errors/bad-request` для битого JSON/не-объекта, `422 /errors/validation` с `errors: [{"pointer", "detail"}]` для ошибок полей).
- После любого изменения API-контракта запускай `make openapi` для обновления `server/openapi.json`; `OPTIONS`-ответы и `GET /openapi.json` генерируются автоматически, ручное дублирование схем в `api_info.py` запрещено.

## Контекст
Контракты API описывались вручную в трёх местах: словарях и `OPTIONS`-обработчиках `src/api/api_info.py`, докстрингах маршрутов `src/api/routes/` и клиентском коде. Это создавало риск рассинхрона (особенно по структурам ответов, которые `api_info.py` вообще не описывал) и не позволяло генерировать клиентские типы из единого машиночитаемого артефакта.

## Решение
1. **Зависимость:** добавляется `pydantic` (v2) в `server/deployment/requirements.txt` и `requirements-dev.txt`. Стандартная библиотека Python (`dataclasses` + `typing`) не даёт встроенной строгой валидации, генерации JSON Schema и метаданных ограничений без написания собственного валидатора и сериализатора схем.
2. **Единый источник правды:** типизированные Pydantic-модели в `src/api/schemas/` + реестр `src/api/registry.py`.
   - JSON body валидируется со `strict=True` и `extra="forbid"` (строки/числа/булевы не приводятся друг к другу молча).
   - Query-параметры явно приводятся из строк (`"true"`/`"false"` для `bool`, `int` для целых, повторённые ключи для списков, запрет дубликатов скаляров) и затем валидируются Pydantic-моделью.
   - Общие ограничения (`not_blank`, `max_bytes`, запрет NUL и одиночных суррогатов, `pattern` + `pattern_reason`, лимиты из колонок `src/db/scheme/`) привязаны к моделям.
3. **Контракт ошибок:** тонкий адаптер `src/api/validation.py` переводит `pydantic.ValidationError` в `Status.error(ErrorType.InvalidParameters, "Wrong request parameters structure", errors=...)` с сохранением прежних `pointer`/`detail` (100% обратная совместимость с `0011` и e2e-тестами).
4. **OpenAPI 3.1 и `OPTIONS`:**
   - `src/api/openapi.py` собирает детерминированный `openapi.json` (`sort_keys=True`, валидные `$ref` в `#/components/schemas/...`, `BearerAuth`, Problem Details `400`/`422`/`401`/`403`/`404`/`409`/`500`).
   - Артефакт сохраняется в `server/openapi.json` командой `make openapi`, копируется в Docker-образ и отдаётся на `GET /openapi.json` (`src/api/routes/openapi.py::api_openapi_get`, покрытый e2e-тестом `tests/routes/test_openapi.py`).
   - `src/api/api_info.py` не содержит ручных списков маршрутов и полей: `OPTIONS`-маршруты генерируются автоматически из реестра контрактов.
5. **Контроль дрейфа:** `src/api/tests/test_openapi.py` запускается в `make verify` и `make test-unit` и проверяет равенство `server/openapi.json` с текущей схемой приложения, детерминированность сериализации, валидность всех `$ref` и наличие описаний RFC 9457.

## Почему
- **Одна минимальная зависимость:** сохраняем чистый Flask, цепочку декораторов (`@safe_api` / `@log_request` / `@log.timer`), `CORS`, `mypy --strict` с `disallow_any_explicit = true` и `vulture`.
- **Настоящий *Parse, don't validate*:** роуты получают типизированные объекты запроса и сериализуют ответы через типизированные модели вместо нетипизированных словарей.
- **Без ломки клиента и тестов:** сохраняются формат ошибок RFC 9457, точные тексты `errors[].detail` и ответы `OPTIONS`, а клиент получает готовый `server/openapi.json` для автогенерации типов.

## Варианты

### Вариант A: `pydantic` v2 + тонкий реестр и генератор OpenAPI 3.1 (выбран)
- Плюсы: минимальная зависимость, полная совместимость с `mypy --strict`, 100% контроль над форматом ошибок RFC 9457 и query/strict-JSON парсингом.
- Минусы: ~250 строк собственного кода реестра, генератора OpenAPI и адаптера ошибок.

### Вариант B: `flask-openapi3` / `spectree`
- Плюсы: готовый генератор OpenAPI и встроенный UI.
- Минусы: конфликт с порядком декораторов и `mypy --strict` (`disallow_any_explicit`), необходимость перехватывать чужой формат ошибок валидации.
- Почему не выбран: обход ограничений библиотеки сложнее и хрупче тонкого собственного генератора.

### Вариант C: `APIFlask` (marshmallow + webargs)
- Плюсы: зрелый фреймворк поверх Flask.
- Минусы: тяжёлый стек, замена `Flask`, слабее статическая типизация под `mypy --strict`.
- Почему не выбран: противоречит принципу простоты и минимальности зависимостей.

## Последствия
- **Бэкенд:** все новые и изменяемые эндпоинты обязаны объявлять Pydantic-схемы и обновлять `server/openapi.json` через `make openapi` (контролируется в `make verify` и `make test-unit`). Исключение для рекурсивного дерева комментариев в `GET /articles/{id}` (`server/src/api/routes/articles_item.py`): каждый узел валидируется через `CommentTreeNodeResponse`, но итоговый JSON-массив собирается итеративно в `Response`, так как `pydantic_core` (~255 уровней) и `json.dumps` в Python 3.10 (~480 уровней) имеют встроенные лимиты глубины рекурсии.
- **Клиент:** обратная совместимость HTTP-контракта и `OPTIONS` сохранена; клиент может переходить на генерацию TypeScript-типов из `server/openapi.json` (или `GET /openapi.json`).

## Что осталось сделать
- [x] Добавить `pydantic` и реализовать `src/api/schemas/`, `validation.py`, `registry.py`, `openapi.py`.
- [x] Перевести все 26 операций в `src/api/routes/` и автогенерировать `api_info.py`.
- [x] Добавить `GET /openapi.json`, `server/openapi.json`, тест дрейфа и e2e-тест.
- [x] Обновить `ARCH_INVARIANTS.md`, `README.md` и скилл `dailytelefrog-new-api-method`.

## Условия пересмотра
- Если в API появятся сложные полиморфные схемы, multipart-загрузки файлов или потребность в интерактивном Swagger/Redoc UI, рассмотреть расширение генератора OpenAPI или подключение UI-плагина поверх готового `GET /openapi.json`.
