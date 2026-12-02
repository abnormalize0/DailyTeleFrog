---
id: 0072
title: Устранить амплификацию запросов в requested_data и ограничить списки в схемах
areas: [api, backend, tests]
date: 2026-12-02
---

# 0072. Устранить амплификацию запросов в `requested_data` и ограничить списки в схемах

## Проблема
В `src/backend.py:18-30` (`_collect_fields`) параметр `requested_data` для `GET /users/me`, `GET /articles/{id}/data` и `GET /comments/{id}` не дедуплицируется и не ограничен по длине в Pydantic-схемах (`src/api/schemas/users.py:100-106`, `src/api/schemas/articles.py:182-188`, `src/api/schemas/comments.py:27-33`). Передача `?requested_data=rating` 500 раз подряд вызывает 500 одинаковых SQL-запросов в одной транзакции.

Кроме того, списки `ArticlesPostRequest.tags` (`src/api/schemas/articles.py:60-63`) и списки в `UsersMePatchRequest` (`sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` в `src/api/schemas/users.py:153-172`) не имеют ограничения `max_items`.

## Что нужно сделать
1. Дедуплицировать `requested_data` в `_collect_fields` через `dict.fromkeys(requested_data)` (с сохранением порядка).
2. Добавить разумные ограничения `max_items` для `requested_data`, `ArticlesPostRequest.tags` и списочных полей `UsersMePatchRequest` в `src/api/schemas/`.
3. Перегенерировать `server/openapi.json` (`make openapi`) и добавить негативные тесты на превышение `max_items` и дедупликацию `requested_data`.

## Готово, когда
- Повторяющиеся ключи в `requested_data` не вызывают повторных SQL-запросов.
- Все перечисленные списочные поля имеют `max_items`, отражённый в `server/openapi.json`, и отклоняют превышение с кодом `422`.
- `make verify` и полный `make test` проходят без ошибок.
