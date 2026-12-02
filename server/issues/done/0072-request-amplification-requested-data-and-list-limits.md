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

## Итог

- **Ветка:** `issue-0072-request-amplification-requested-data-and-list-limits`
- **Что сделано:**
  - В `src/backend.py` (`_collect_fields`) добавлена дедупликация ключей через `dict.fromkeys(keys)` с сохранением порядка.
  - В `src/api/schemas/users.py`, `src/api/schemas/articles.py`, `src/api/schemas/comments.py` добавлены ограничения `max_items`:
    - `UsersMeGetQuery.requested_data`: `len(USER_DATA_FIELDS)` (`11`);
    - `ArticlesDataGetQuery.requested_data`: `len(ARTICLE_DATA_FIELDS)` (`8`);
    - `CommentsItemGetQuery.requested_data`: `len(COMMENT_DATA_FIELDS)` (`6`);
    - `ArticlesPostRequest.tags`: `ARTICLE_TAGS_MAX_ITEMS = 30`;
    - `UsersMePatchRequest` (`sub-tags`, `blocked-tags`, `sub-users`, `blocked-users`): `USER_RELATIONS_PATCH_MAX_ITEMS = 50`.
  - Перегенерирован `server/openapi.json` (`make openapi`).
  - Добавлены unit-тесты `test_requested_data_deduplicates_sql_queries` (`src/tests/test_backend.py`) и `test_list_fields_max_items_limits` (`src/api/tests/test_shared.py`); автоматические e2e-проверки `max_items` покрыты через `check_endpoint_structure`.
- **Причины и решения:**
  - Для `requested_data` лимит привязан к `len(*_DATA_FIELDS)`, чтобы автоматически оставаться в синхроне при добавлении новых полей; дубликаты в пределах лимита дедуплицируются в `_collect_fields` без повторных SQL-запросов.
  - Для `ArticlesPostRequest.tags` выбран лимит `30` (согласовано с `ARTICLE_FILTER_MAX_ITEMS = 30` в `GET /articles` и существующим e2e-тестом в `tests/routes/test_articles.py`).
  - Для списков в `PATCH /users/me` выбран лимит `50` на запрос, чтобы ограничить число SQL-операций в одной транзакции.
