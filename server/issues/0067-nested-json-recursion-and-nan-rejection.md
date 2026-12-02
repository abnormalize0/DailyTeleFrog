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
