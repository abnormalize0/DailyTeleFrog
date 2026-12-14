---
id: 0095
title: Ограничить целочисленные границы в API и decode_cursor и запретить NUL в path username
areas: [api, db, articles, comments, users, tests]
date: 2026-12-11
---

# 0095. Ограничить целочисленные границы в API и `decode_cursor` и запретить `\x00` в path `<username>`

## Задача
Закрыть векторы `500 UnexpectedError` на клиентском вводе для неограниченных целых чисел (`>= 10**309`, 309+ цифр → MySQL 8 `ER_ILLEGAL_VALUE_FOR_TYPE (1367): Illegal double`) и обход глобального запрета NUL-байта (`\x00`) в path-параметре `<username>`.

## Что известно
- В `src/api/routes/` 14 эндпоинтов принимают `<int:article_id>` и `<int:comment_id>`: `IntegerConverter` в Werkzeug не задаёт `max=...` и пропускает до 4300 цифр, которые через `mysqlclient` уходят в SQL как некавычечный числовой литерал.
- В `src/api/schemas/articles.py`:
  - `ArticlesGetQuery` (`upper_date`, `lower_date`, `upper_rating`, `lower_rating`) объявлены как `int | None` без `ge`/`le`.
  - `ArticlesCommentsPostRequest.parent: int` не имеет `ge`/`le` (включая отрицательные значения меньше `-1` и сверхбольшие положительные числа).
- В `src/db/article_feed.py::decode_cursor` проверяется только `raw_id <= 0`, без верхних/нижних границ для `raw_id` (32-bit `INT`) и `raw_val` (64-bit `BIGINT`); числа > 65 цифр MySQL приводит к `DOUBLE` с потерей точности.
- Текущий e2e-тест `tests/routes/test_errors.py::test_id_larger_than_column` проверяет только `10**30`, но не `>= 10**309`.
- В `src/api/routes/users_subscription.py` и `src/api/routes/users_blacklist.py` path-параметр `<username>` не проверяется на `\x00` (`is_valid_text`), из-за чего `PUT /users/abc%00def/subscription` передаёт `\x00` в SQL и эхо-возвращает `\u0000` в `detail` ответа `404` (нарушает `decisions/0007-input-rules.md`).

## Готово, когда
- В `ArticlesGetQuery` (`lower_date`, `upper_date`, `lower_rating`, `upper_rating`) и `ArticlesCommentsPostRequest` (`parent`) заданы явные целочисленные границы (`INT32` / `INT64`), а в `decode_cursor` валидируются границы `raw_id` и `raw_val` (выход за пределы возвращает `422 /errors/validation`).
- Path-параметры `<int:article_id>` и `<int:comment_id>` защищены от чисел > 32-bit `INT` (возвращают `404`, не доходя до MySQL `1367` / `500`).
- Path-параметр `<username>` в `/users/<username>/subscription` и `/users/<username>/blacklist` отклоняет `\x00` (и невалидный Unicode) без проброса в SQL/ответ.
- Перегенерирован `server/openapi.json` (`make openapi`), добавлены негативные unit- и e2e-тесты (включая `10**310` и `%00` в `<username>`).
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0095-int-bounds-and-username-path-nul-validation`
- **Что сделано:**
  - В `src/db/scheme/base.py` вынесены единые константы границ MySQL `INT32_MAX`, `INT64_MIN`, `INT64_MAX`.
  - В `src/api/schemas/articles.py` добавлены ограничения `ge`/`le`: `INT64_MIN..INT64_MAX` для `lower_date`, `upper_date`, `lower_rating`, `upper_rating` в `ArticlesGetQuery` и `-1..INT32_MAX` для `parent` в `ArticlesCommentsPostRequest`.
  - В `src/db/article_feed.py::decode_cursor` добавлена проверка границ `1 <= raw_id <= INT32_MAX` и `INT64_MIN <= raw_val <= INT64_MAX` (а также перехват `ValueError` из `json.loads` для чисел длиннее 4300 цифр).
  - В `src/api/shared.py` зарегистрирован URL-конвертер `_Int32Converter` для `<int:*>` (`max=INT32_MAX` и перехват `ValueError` → `RoutingValidationError`), защищающий все 14 `<int:*>`-ручек на границе Flask (`404` до БД); в `src/api/openapi.py` для `<int:*>` path-параметров добавлены `minimum: 0` и `maximum: INT32_MAX`.
  - В `src/api/validation.py` добавлен `validate_path_text` и подключён во всех 4 ручках `src/api/routes/users_subscription.py` и `src/api/routes/users_blacklist.py` (`422 /errors/validation` до обращения к БД без эха `\x00`).
  - Перегенерирован `openapi.json`, добавлены unit- и e2e-тесты (`src/api/tests/test_int_bounds_and_path_validation.py`, `tests/routes/test_int_bounds_and_path_validation.py`) и по согласованию с пользователем обновлён `tests/routes/test_errors.py::test_id_larger_than_column`.
- **Причины и решения:**
  - Ограничение `IntegerConverter` на уровне `app.url_map.converters["int"]` закрывает все существующие и будущие `<int:*>`-маршруты в одной точке до сессии БД, логов и эха 4300-значного числа в `detail` (по аналогии с `/articles/abc` → Flask `404 about:blank`).
  - При добавлении новых маршрутов со строковыми path-параметрами (например, `GET /users/{username}` в задаче `0086`) следует переиспользовать `validate_path_text`.
