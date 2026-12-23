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

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-007`.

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

- [x] AC-01 (AUD-20261221-0456784-007). `SortColumn` и `SortDirection` определены в одном месте и переиспользуются в `src/api/schemas/articles.py` и `src/db/article_feed.py` без изменения `server/openapi.json`.
- [x] AC-02 (AUD-20261221-0456784-007). Парные колонки `ArticleTag.tag_name` / `TagRelation.tag_name` и `User.nickname` / `UserNameHistory.old_name` используют общие константы из `src/db/scheme/base.py`, а равенство их длин закреплено unit-тестом.
- [x] AC-03 (AUD-20261221-0456784-007). Проверка `MAX_CONTENT_LENGTH` → `RequestEntityTooLarge` вынесена в один общий хелпер и переиспользуется в `decorators.py` и `validation.py` с сохранением приоритета `413 > 400 > 422`.

## Проверочные сценарии

- AC-01. Проверить `make openapi` (`git diff openapi.json` пуст) и `src/api/tests/test_openapi.py`.
- AC-02. Unit-тест сверяет длину колонок парных таблиц `tag_name` и `nickname`/`old_name` из `scheme.Base.metadata`.
- AC-03. `src/api/tests/test_decorators.py` и `tests/routes/test_logging.py` подтверждают сохранение приоритета `413 > 400 > 422`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0159-deduplicate-sort-lengths-and-413`.
- **Что сделано:**
  - в `src/db/article_feed.py` порядок литералов `SortDirection` выровнен под контрактный `Literal["descending", "ascending"]`, а `src/api/schemas/articles.py` (`ArticlesGetQuery`) переведён на прямой импорт `SortColumn` и `SortDirection` из `src.db.article_feed`;
  - в `src/db/scheme/base.py` вынесены общие константы `TAG_NAME_MAX_LENGTH = 64` и `NICKNAME_MAX_LENGTH = 32`, на которые переведены `ArticleTag.tag_name`, `TagRelation.tag_name`, `User.nickname` и `UserNameHistory.old_name`;
  - в `src/api/errors.py` вынесен общий хелпер `enforce_max_content_length()` (без нарушения изоляции `import-linter` от `src.db.scheme`/`sqlalchemy`), переиспользуемый в `src/api/decorators.py::_summarize_body` и `src/api/validation.py::parse_body`;
  - в `src/db/tests/test_scheme.py` добавлен `test_paired_string_column_lengths_match_shared_constants`, а в `src/api/tests/test_deduplicated_helpers.py` — `test_sort_literals_share_single_definition_and_contract_order` и `test_enforce_max_content_length_boundary_and_unset_limits` (только дописыванием в конец файлов без правки существующих тестов).
- **Причины и решения:** три дубля возникли из-за независимого копирования литералов, длин колонок и проверки `Content-Length` при развитии схем и задаче `0132`. Порядок `SortDirection` приведён к `Literal["descending", "ascending"]` в едином определении `src/db/article_feed.py`, чтобы сохранить байт-в-байт идентичность `openapi.json` и сообщений `must be one of [...]`. Хелпер `enforce_max_content_length` размещён в `src/api/errors.py`, потому что его уже импортируют оба потребителя (`decorators.py` и `validation.py`), а сам модуль изолирован от SQLAlchemy/БД.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `make openapi` + `git diff openapi.json` (пустой diff); `src/api/tests/test_openapi.py` (`18 passed`); `src/api/tests/test_deduplicated_helpers.py::test_sort_literals_share_single_definition_and_contract_order` (`PASSED`); `tests/routes/test_articles.py` (`PASSED`) | PASS |
| AC-02 | `src/db/tests/test_scheme.py::test_paired_string_column_lengths_match_shared_constants` (`PASSED` в Docker с MySQL: метаданные `scheme.Base.metadata`, DDL `inspect(db_engine)` и запись `N` / `DataError` на `N+1` в обеих парных таблицах) | PASS |
| AC-03 | `src/api/tests/test_deduplicated_helpers.py::test_enforce_max_content_length_boundary_and_unset_limits` (`PASSED`); `src/api/tests/test_decorators.py::test_oversized_text_plain_returns_413_without_reading_stream` (`PASSED`); `tests/routes/test_logging.py::test_request_size_boundary_and_content_type_priority` (`PASSED`); `make verify` (`GUARD PASSED`, `86 passed`, `QUALITY GATE PASSED`) и `make test` (`899 passed` unit + `157 passed` e2e) | PASS |

**Проверенные аналогичные места:**
- `src/db/article.py`, `src/backend.py` — уже используют `article_feed.SortColumn`/`SortDirection`; остальные `Literal[...]` в `src/api/schemas/` и `src/api/registry.py` не дублируются между слоями (`src/api/tests/test_shared.py::_SortColumnModel` — локальная тестовая модель).
- `src/db/scheme/*.py` — все внешние ключи на `users.username` наследуют тип через `ForeignKey("users.username")`; `access_tokens.token` и `refresh_tokens.token` (`String(64)`) хранят независимые SHA-256 hexdigest; `relation_type`/`reaction_type` (`String(16, collation="utf8mb4_0900_bin")`) защищены `CheckConstraint`; других парных пользовательских строковых колонок без FK нет.
- `src/api/` — единственные две точки явной проверки `request.max_content_length` / `request.content_length` (`decorators.py` и `validation.py::parse_body`) сведены к `errors.enforce_max_content_length()`; маршруты без тела защищены `@log_request` до обработчика.
