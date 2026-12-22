---
id: 0152
title: Ужесточить строгий ASCII-парсинг целых чисел в query и path
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-004]
---

# 0152. Ужесточить строгий ASCII-парсинг целых чисел в query и path

## Цель

Убрать приём пробелов, управляющих символов, подчёркиваний, ведущего знака `+`, ведущих нулей и не-ASCII цифр в целочисленных query- и path-параметрах, выровняв строгость парсинга с `bool` в query и `strict=True` в JSON-теле.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-004`.

1. `src/api/validation.py:306-318` (`parse_query_value`, ветка `int(value)`) принимает в `GET /articles` (`limit`, `lower_date`, `upper_date`, `lower_rating`, `upper_rating`) строки `"1_0"`, `" 10 "`, `"\t10\n"`, `"+10"`, `"0010"`, `"١٠"`, `"１０"` и молча превращает их в `10` вместо `422 /errors/validation` (`"must be int"`).
2. `src/api/shared.py:42-72` (`_Int32Converter`) наследует `werkzeug.routing.IntegerConverter` с дефолтным regex `\d+` без `re.ASCII`, из-за чего все 12 `<int:*>` маршрутов принимают не-ASCII цифры (`/articles/١` → `article_id=1`) и ведущие нули (`/articles/001` → `1`) вместо `404`.

## Инварианты

- Целочисленные query-параметры принимают только каноническую ASCII-запись целого числа (`0` или опциональный `-` + `[1-9][0-9]*`, без пробелов, управляющих символов, `_`, `+`, ведущих нулей и не-ASCII цифр); прочие значения возвращают `422 /errors/validation` с `detail: "must be int"`.
- URL path-конвертер `<int:*>` (`_Int32Converter`) принимает только канонические ASCII-цифры (`0` или `[1-9][0-9]*` в пределах `0..INT32_MAX`); не-ASCII цифры и ведущие нули (`001`) не матчатся и возвращают `404`.

## Первопричина

В `parse_query_value` использован встроенный Python `int(value)` без предварительной ASCII-проверки, а в `_Int32Converter` не переопределён строгий ASCII `regex`.

## Область изменений

- `src/api/validation.py` (`parse_query_value` для `"int"`).
- `src/api/shared.py` (`_Int32Converter`).
- Unit- и e2e-тесты: `src/api/tests/test_shared.py` (или новый файл `src/api/tests/test_int_query_path_parsing.py`), `tests/routes/test_int_bounds_and_path_validation.py`.

## Ограничения

- Не ломать валидные `0`, отрицательные значения для `lower_rating`/`upper_rating`/`lower_date`/`upper_date` (например `-1`, `0`, `10`) и путь `/articles/0` (попадает в обработчик и даёт доменную `404`, если id 0 не существует).
- `server/openapi.json` не меняется.
- При правке существующих тестов требуется явное согласование `ALLOW_TEST_CHANGES_PATHS` (предпочтительно добавить новые тесты в отдельный файл либо согласовать расширение существующего).

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-004). В `GET /articles` значения `"1_0"`, `" 10 "`, `"\t10\n"`, `"+10"`, `"0010"`, `"-0"`, `"١٠"`, `"１０"` для `limit` и других `int`-параметров отклоняются с `422 /errors/validation` и `errors == [{"pointer": "/<field>", "detail": "must be int"}]`, при этом валидные `"0"`, `"-1"`, `"10"` принимаются.
- [x] AC-02 (AUD-20261221-0456784-004). На маршрутах с `<int:article_id>` и `<int:comment_id>` пути `/articles/١`, `/articles/001`, `/comments/01/like` возвращают `404` Problem Details, а `/articles/1` и `/articles/0` маршрутизируются штатно.

## Проверочные сценарии

- AC-01. Unit-тесты `parse_query_value` и e2e-запросы к `GET /articles` для всех невалидных форматов (включая `lower_rating=-0`, `limit=1_0`, `limit=%2010%20`, `limit=%0910%0a`, `limit=%2B10`, `limit=0010`, `limit=%D9%A1%D9%A0`) и валидных (`limit=10`, `lower_rating=-5`, `upper_rating=0`).
- AC-02. Unit-тесты `app.url_map.bind` и e2e-запросы `GET /articles/%D9%A1`, `GET /articles/001`, `GET /comments/001` → `404 application/problem+json`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка:** `issue-0152-strict-int-query-and-path-parsing`
- **Что сделано:**
  - В `src/api/validation.py` добавлен паттерн `_STRICT_ASCII_INT_RE = re.compile(r"0|-?[1-9][0-9]*")` и проверка `fullmatch` в `parse_query_value` для `"int"` (с сохранением `except ValueError` на лимит `int_max_str_digits`).
  - В `src/api/shared.py` (`_Int32Converter`) переопределён строгий ASCII `regex = r"(?:0|[1-9][0-9]*)"` (для `signed=True` — `r"(?:0|-?[1-9][0-9]*)"`) и добавлена проверка `self._value_re.fullmatch(value)` в `to_python`.
  - Добавлены unit-тесты в `src/api/tests/test_int_query_path_parsing.py` и e2e-тесты в `tests/routes/test_int_query_path_parsing.py`.
- **Причины и решения:**
  - Встроенный `int(value)` и дефолтный `IntegerConverter.regex = r"\d+"` в Werkzeug без `re.ASCII` принимают пробелы, `\t\n\r`, `_`, `+`, ведущие нули, `-0` и не-ASCII цифры (`١٠`, `１０`).
  - В `validation.py` использован `fullmatch` (а не `^...$` с `match`), чтобы не пропускать завершающий `\n` (`"10\n"`).
  - В `_Int32Converter` проверка скомпилированным `self._value_re` в `to_python` дополнительно закрывает прямой вызов `to_python` и гарантирует консистентность `signed=True` без `-0`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/api/tests/test_int_query_path_parsing.py` (`test_parse_query_value_*`, `test_parse_query_articles_*`, `test_parse_query_list_int_rejects_non_canonical_item_with_index`) и `tests/routes/test_int_query_path_parsing.py::test_articles_get_rejects_non_canonical_int_query_params` — PASS (`make test`: 896 unit + 157 e2e passed) | PASS |
| AC-02 | `src/api/tests/test_int_query_path_parsing.py` (`test_url_map_*`, `test_client_returns_404_problem_details_for_non_canonical_int_path`, `test_int32_converter_signed_mode_also_rejects_minus_zero_and_non_canonical`) и `tests/routes/test_int_query_path_parsing.py::test_int_path_routes_reject_non_ascii_and_leading_zeros` — PASS (`make test`: 896 unit + 157 e2e passed) | PASS |

**Проверенные аналогичные места:**
- Все 5 подклассов `StrictQueryModel` (`ArticlesGetQuery`, `ArticlesDataGetQuery`, `CommentsDataGetQuery`, `TagsRelationQuery`, `UsersMeGetQuery`) — `int`-поля присутствуют только в `ArticlesGetQuery`.
- Списки `list[int]` и `IntEnum` в `parse_query` проходят через тот же `parse_query_value` (проверено unit-тестом для `list[int]`).
- Все 15 `<int:*>` правил маршрутизации (`articles_item`, `articles_data`, `articles_like`, `articles_dislike`, `articles_comments`, `comments_item`, `comments_data`, `comments_like`, `comments_dislike`) используют общий `_Int32Converter`.
- `src/db/article_feed.py::decode_cursor` и JSON-тела (`StrictBodyModel`, `strict=True`) используют строгий JSON-разбор и `type(...) is int` — дефекту не подвержены.
