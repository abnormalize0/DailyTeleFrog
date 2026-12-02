---
id: 0067
title: Исключить 500 RecursionError на вложенном JSON и запретить NaN/Infinity
areas: [api, tests]
date: 2026-12-02
---

# 0067. Исключить `500 RecursionError` на вложенном JSON и запретить `NaN`/`Infinity`

## Проблема
На границе разбора JSON-входа в `POST /articles` (поля `body` / `preview`) обнаружены две ошибки:
1. `_contains_nul` в `src/api/text_rules.py` работает рекурсивно и падает с `RecursionError` (`500`) на глубоко вложенном JSON.
2. `json.loads` по умолчанию принимает `NaN`/`Infinity`/`-Infinity`, которые сохраняются в БД и ломают `JSON.parse()` в браузерах при отдаче.

## Что нужно сделать
1. Переписать `_contains_nul` в `src/api/text_rules.py` итеративно (на явном стеке без рекурсии).
2. Возвращать `422` при `RecursionError` или превышении безопасного лимита глубины JSON.
3. Запретить non-finite float (`NaN`, `Infinity`, `-Infinity`) на входе `parse_body` / `text_rules` и при сериализации передавать `allow_nan=False`.
4. Добавить простые негативные unit- и e2e-тесты на глубоко вложенный JSON и `NaN`/`Infinity`.

## Готово, когда
- Глубоко вложенный JSON не вызывает `500 RecursionError` и возвращает `422`.
- `NaN`/`Infinity`/`-Infinity` отклоняются на входе и не попадают в БД и ответы API.
- `make verify` и `make test` проходят без ошибок.


## Итог

- **Ветка:** `issue-0067-nested-json-recursion-and-nan-rejection`
- **Что сделано:**
  - В `src/api/text_rules.py` переписана `_contains_nul` итеративно на явном стеке, добавлены `MAX_JSON_DEPTH = 64`, итеративные проверки `exceeds_max_depth` и `contains_non_finite_float`, в `stored_size` и `is_valid_text` передан `allow_nan=False`, а `unexpected_body_errors` защищена от `RecursionError`.
  - В `src/api/validation.py` добавлены проверки глубины вложенности и non-finite float (`NaN`/`Infinity`/`-Infinity`) с возвратом `422` (`ErrorType.InvalidParameters`) в `_validate_single_field`, а также перехват `RecursionError` в `parse_body` и `validate_model`.
  - В `src/api/decorators.py` (`log_request`) перехватывается `RecursionError` при чтении/логировании глубоко вложенного тела запроса до входа в `parse_body`.
  - В `src/api/shared.py` подключён `_StrictJSONProvider(DefaultJSONProvider)` с `allow_nan=False` для всех HTTP-ответов Flask; `allow_nan=False` также передан во все вызовы `json.dumps` в `src/api/shared.py`, `src/api/errors.py`, `src/db/article.py` и `src/api/routes/articles_item.py`.
  - Добавлены unit-тесты (`src/api/tests/test_text_rules.py`) и e2e-тесты (`tests/routes/test_articles.py`) на глубоко вложенный JSON и `NaN`/`Infinity`/`-Infinity`.
- **Причины и решения:**
  - Рекурсивный `_contains_nul` и `json.dumps` / `pydantic_core` на глубоко вложенном JSON приводили к `500 RecursionError`. Лимит `MAX_JSON_DEPTH = 64` с запасом покрывает структуры редактора статей и гарантированно ниже лимитов рекурсии `pydantic_core` и `json.dumps` при чтении/записи.
  - `json.loads` по умолчанию принимает `NaN`/`Infinity`/`-Infinity`, которые не соответствуют RFC 8259 и ломают `JSON.parse()` в браузерах. Отклонение на границе `validation.py`/`text_rules.py` с `422` и `pointer` согласовано с остальной валидацией, а `allow_nan=False` в сериализации гарантирует, что non-finite float не попадёт в БД и ответы API.
