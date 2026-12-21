---
id: 0159
title: Устранить дубли SortColumn/SortDirection, парных длин колонок БД и проверки 413
areas: [api, db, architecture, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-007]
---

# 0159. Устранить дубли `SortColumn`/`SortDirection`, парных длин колонок БД и проверки `413`

## Цель

Убрать три несвязанных дубля с риском рассинхронизации: литералы сортировки ленты (`article_feed.py` vs `schemas/articles.py`), парные длины колонок БД (`tag_name`, `nickname`) и проверку `MAX_CONTENT_LENGTH` → `413` (`decorators.py` vs `validation.py`).

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-007`.

1. `src/db/article_feed.py:29-30` объявляет `SortColumn = Literal["creation_date", "rating"]` и `SortDirection = Literal["ascending", "descending"]`, а `src/api/schemas/articles.py:122-123` дублирует литералы вручную с обратным порядком `Literal["descending", "ascending"]`.
2. `src/db/scheme/article_tag.py:25` и `src/db/scheme/tag_relation.py:29` независимо задают `String(64)`; `src/db/scheme/user.py:33` и `src/db/scheme/user_name_history.py:31` независимо задают `String(32)`. `src/api/schemas/base.py:64,70` извлекает длину только с одной из двух таблиц, а равенство парных колонок не закреплено тестом — изменение одной таблицы приведёт к `DataError 500` на записи во вторую.
3. `src/api/decorators.py:66-74` и `src/api/validation.py:303-310` дублируют 7-строчную проверку `max_content_length` / `content_length` с выбросом `RequestEntityTooLarge()`.

## Инварианты

- `SortColumn`/`SortDirection`, длины парных колонок (`tag_name`, `nickname`) и проверка `413` имеют по одному источнику правды.
- Контракт API, сообщения об ошибках и `server/openapi.json` не меняются (порядок литералов в JSON Schema `enum` сохраняется).

## Первопричина

Ручное копирование литералов и хелперов при независимом добавлении схем и фиксе `0132`.

## Область изменений

- `src/db/article_feed.py`, `src/api/schemas/articles.py`.
- `src/db/scheme/base.py`, `src/db/scheme/article_tag.py`, `src/db/scheme/tag_relation.py`, `src/db/scheme/user.py`, `src/db/scheme/user_name_history.py`, `src/db/tests/test_scheme.py`.
- `src/api/decorators.py`, `src/api/validation.py` (единый хелпер проверки `MAX_CONTENT_LENGTH`).

## Ограничения

- Не менять порядок значений в `server/openapi.json` (`make openapi` должен дать пустой diff) и тексты ошибок `must be one of [...]`.
- Правка `src/db/tests/test_scheme.py` требует согласования `ALLOW_TEST_CHANGES_PATHS` (либо добавить отдельный тест равенства парных колонок).

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-007). `SortColumn` и `SortDirection` определены в одном месте и переиспользуются в `src/api/schemas/articles.py` и `src/db/article_feed.py` без изменения `server/openapi.json`.
- [ ] AC-02 (AUD-20261221-0456784-007). Парные колонки `ArticleTag.tag_name` / `TagRelation.tag_name` и `User.nickname` / `UserNameHistory.old_name` используют общие константы из `src/db/scheme/base.py`, а равенство их длин закреплено unit-тестом.
- [ ] AC-03 (AUD-20261221-0456784-007). Проверка `MAX_CONTENT_LENGTH` → `RequestEntityTooLarge` вынесена в один общий хелпер и переиспользуется в `decorators.py` и `validation.py` с сохранением приоритета `413 > 400 > 422`.

## Проверочные сценарии

- AC-01. Проверить `make openapi` (`git diff openapi.json` пуст) и `src/api/tests/test_openapi.py`.
- AC-02. Unit-тест сверяет длину колонок парных таблиц `tag_name` и `nickname`/`old_name` из `scheme.Base.metadata`.
- AC-03. `src/api/tests/test_decorators.py` и `tests/routes/test_logging.py` подтверждают сохранение приоритета `413 > 400 > 422`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.
