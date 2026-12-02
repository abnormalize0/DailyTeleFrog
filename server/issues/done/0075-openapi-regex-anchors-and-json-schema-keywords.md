---
id: 0075
title: Заякорить regex pattern и привести openapi.json к стандарту JSON Schema 2020-12
areas: [api, tests, docs]
date: 2026-12-02
---

# 0075. Заякорить regex `pattern` и привести `openapi.json` к стандарту JSON Schema 2020-12

## Проблема
Выявлен рассинхрон между рантайм-валидацией и генерируемым `server/openapi.json` (`src/api/openapi.py:105-128`, `src/api/schemas/base.py`):
1. В рантайме `src/api/text_rules.py:118` проверяет `re.fullmatch(pattern, value)`, но в `openapi.json` поля `pattern` не заякорены (`^...$`), из-за чего OpenAPI-валидаторы и кодогенераторы допускают частичное совпадение (например, `"pattern": "[a-z0-9_-]+"` для `username` или `"[^\\x00-\\x1f\\x7f]*"` для `avatar`).
2. Ограничения `max_items`, `item_min`, `item_max_length`, `item_pattern`, `max_bytes`, `not_blank`, `allowed`, `structure` выгружаются в `openapi.json` как нестандартные поля без маппинга в JSON Schema 2020-12 (`maxItems`, `items.minimum`, `items.maxLength`, `items.pattern`) и без префикса `x-` для кастомных расширений.
3. В `decisions/0020-contract-first-openapi.md:37` указан ответ `500`, однако `_build_error_responses` (`src/api/openapi.py:209-241`) не добавляет `500` в операции.

## Что нужно сделать
1. Заякорить `pattern` в `openapi.json` (`^...$`) через `_normalize_input_property` или константы схем.
2. Замаппить `max_items` / `item_*` на стандартные поля JSON Schema 2020-12 (`maxItems`, `items.minimum`, `items.maxLength`, `items.pattern`), а кастомные метаданные вынести под `x-*` (сохранив совместимость формата `OPTIONS` в `api_info.py` или явно синхронизировав его).
3. Согласовать описание `500` между `_build_error_responses` в `src/api/openapi.py` и `decisions/0020-contract-first-openapi.md`.
4. Перегенерировать `server/openapi.json` (`make openapi`) и добавить проверки в `src/api/tests/test_openapi.py`.

## Готово, когда
- В `server/openapi.json` все `pattern` заякорены, стандартные ограничения выражены через JSON Schema 2020-12, а кастомные расширения имеют префикс `x-`.
- `make openapi` не даёт дрейфа, `make verify` и полный `make test` проходят без ошибок.


## Итог: WontFix — избыточная полировка JSON Schema, не влияющая на работу клиентов
