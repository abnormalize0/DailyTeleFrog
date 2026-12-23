---
id: 0160
title: Исправить сообщение ошибки too_long для вложенных списков в src/api/validation.py
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-009]
---

# 0160. Исправить сообщение ошибки `too_long` для вложенных списков в `src/api/validation.py`

## Цель

Устранить семантически неверное сообщение `"items must be at most N characters"` в ветке `err_type == "too_long"` при `is_list_item=True` в `src/api/validation.py:191-192`.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-009`.

`src/api/validation.py:189-193`:
```python
if err_type == "too_long":
    max_len = ctx.get("max_length")
    if is_list_item:
        return f"items must be at most {max_len} characters"
    return f"must contain at most {max_len} items"
```
Воспроизведено E1 на Pydantic 2.14.4: для `list[Annotated[str, Field(max_length=2)]]` Pydantic всегда генерирует `type="string_too_long"` (обрабатывается выше на строке 187), никогда не `"too_long"`. Ветка 191–192 срабатывает на вложенных списках `list[Annotated[list[int], Field(max_length=2)]]` и выдаёт ложное `"items must be at most 2 characters"` вместо `"items must contain at most 2 items"`.

## Инварианты

Ошибки `too_long` для элементов списка (вложенных коллекций) формулируются в терминах количества элементов (`items`), а не символов (`characters`), не ломая `string_too_long` для списков строк.

## Первопричина

При переносе валидации на Pydantic v2 (`0090`) ошибочно предположили, что `too_long` с `is_list_item=True` относится к длине строки-элемента.

## Область изменений

- `src/api/validation.py:189-193` (и проверить симметричную ветку `too_short` / `string_too_short` рядом).
- `src/api/tests/test_native_pydantic_validation.py` (или новый тест в `src/api/tests/`).

## Ограничения

- Не менять тексты ошибок для `string_too_long`, `string_too_short` и `too_long` уровня внешнего списка.
- Правка существующих тестов требует `ALLOW_TEST_CHANGES_PATHS` (либо добавить новый тестовый файл в `src/api/tests/`).

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-009). Для модели со вложенным списком `list[Annotated[list[int], Field(max_length=2)]]` ошибка превышения длины элемента возвращает `pointer == "/<field>/<index>"` и `detail == "items must contain at most 2 items"`.
- [ ] AC-02 (AUD-20261221-0456784-009). Для `list[Annotated[str, Field(max_length=2)]]` и верхнеуровневого `Field(max_length=2)` на списке тексты ошибок (`"items must be at most 2 characters"` / `"must contain at most 2 items"`) сохраняются без изменений.

## Проверочные сценарии

- AC-01. TDD Red-фаза: тест на модели с `list[Annotated[list[int], Field(max_length=2)]]` падает на получении `"items must be at most 2 characters"`, после правки возвращает `"items must contain at most 2 items"`.
- AC-02. Проверить `list[str]` и верхнеуровневый `max_length` в `src/api/tests/test_native_pydantic_validation.py` и `make test`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Статус** — Отменена (`WontFix`) по решению пользователя (`2026-12-23`, ветка `issue-0158-wire-os-image-build-arg`).
- **Что сделано** — задача снята с `issues/ROADMAP.md` и перенесена в `issues/done/` без реализации.
