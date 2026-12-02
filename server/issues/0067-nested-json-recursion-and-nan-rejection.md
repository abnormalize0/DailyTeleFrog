---
id: 0067
title: Исключить 500 RecursionError на вложенном JSON и запретить NaN/Infinity
areas: [api, tests]
date: 2026-12-02
---

# 0067. Исключить `500 RecursionError` на вложенном JSON и запретить `NaN`/`Infinity`

## Проблема
На границе разбора JSON-входа в `POST /articles` (поля `body` / `preview`) обнаружены две ошибки обработки клиентского ввода:
1. **Глубоко вложенный JSON (`500 RecursionError`):** `_contains_nul` в `src/api/text_rules.py:32-42` работает рекурсивно (2 фрейма стека на уровень). JSON глубиной ~600 уровней успешно парсится `request.get_json()`, но роняет `_contains_nul` с `RecursionError` → `500`. При глубине ~256–450 падает `pydantic_core`, и `_map_pydantic_error` (`src/api/validation.py:196-199`) отдаёт вводящее в заблуждение `{"pointer": "/body", "detail": "must be dict"}`.
2. **Нестандартные литералы `NaN`/`Infinity`/`-Infinity`:** `json.loads` в Python по умолчанию принимает их вопреки RFC 8259. `parse_body` (`src/api/validation.py:221`) пропускает `{"body": {"x": NaN}}`, данные сохраняются в БД, а `GET /articles/{id}` (`src/api/routes/articles_item.py:179`) отдаёт клиенту литеральное `NaN`, которое ломает `JSON.parse()` в браузерах.

## Что нужно сделать
1. Переписать `_contains_nul` в `src/api/text_rules.py` итеративно (на явном стеке без рекурсии).
2. Ввести явный лимит глубины вложенности для `JsonObject` и возвращать понятную ошибку валидации `422` при его превышении.
3. Запретить non-finite float (`NaN`, `Infinity`, `-Infinity`) на границе `parse_body` / `text_rules` (и при сериализации передавать `allow_nan=False`).
4. Добавить негативные unit- и e2e-тесты на глубоко вложенный JSON и `NaN`/`Infinity`.

## Готово, когда
- Глубоко вложенный JSON не вызывает `500 RecursionError` и возвращает детерминированную ошибку `422`.
- `NaN`/`Infinity`/`-Infinity` отклоняются на входе (`400` или `422`) и не попадают в БД и ответы API.
- `make verify` и полный `make test` проходят без ошибок.
