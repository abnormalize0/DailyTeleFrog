---
id: 0108
title: Исправить keyset-курсор ленты под range seek MySQL 8.4 и derived_merge
areas: [db, articles, feeds, tests]
date: 2026-12-14
---

# 0108. Исправить keyset-курсор ленты под `range` seek MySQL 8.4 и `derived_merge`

## Задача
Устранить деградацию keyset-пагинации `GET /articles` в MySQL 8.4 с O(1) B-tree seek (`type='range'`, `key_len=13`) до линейного скана индекса (`type='ref'`, `key_len=1`), а также убрать лишнюю материализацию и проталкивать курсор до вычисления рейтинга при `sort_column="creation_date"` с фильтрами `lower_rating`/`upper_rating`.

## Что известно
- В `src/db/article_feed.py:370-378` (`apply_sort_and_bounds`) курсор задаётся через row-constructor `tuple_(order_expr, id_expr) < (cursor.sort_value, cursor.article_id)`.
- В сочетании с ведущим равенством `articles.is_deleted = false` по составному индексу `ix_articles_is_deleted_creation_date_id (is_deleted, creation_date, id)` оптимизатор диапазонов MySQL 8.4 (см. MySQL 8.4 Reference Manual §10.2.1.22) не использует `(creation_date, id)` в index seek: план откатывается к `type='ref'` с `key_len=1` и сканирует все ранее пролистанные страницы с `Using where`, нарушая цель O(1)-пагинации из `decisions/0028-articles-feed-filters-and-cursor-pagination.md`.
- Тест `src/db/tests/test_scheme.py:250` (`test_explain_uses_composite_indexes`) замаскировал деградацию ослабленной проверкой `assert cursor_plan["type"] in ("ref", "range")` без проверки `type == "range"` и `key_len`.
- При `sort_column == "creation_date"` и заданных `lower_rating`/`upper_rating` (`src/db/article_feed.py:354-378`) запрос оборачивается в `subquery("rated_articles")` со скалярным подзапросом `rating_expression()` в `SELECT`-листе: по MySQL 8.4 §10.2.2.4 такой derived table не мержится (`derived_merge` отключён), целиком материализуется с `Using filesort`, а условие курсора вешается снаружи подзапроса (после расчёта рейтинга всех статей диапазона дат), а не на внутренний `query`.
- Правка существующего `src/db/tests/test_scheme.py` потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- До правки `src/` воспроизведена Red-фаза TDD на `EXPLAIN` курсорного запроса `feed_get` (`type == "range"`, полный `key_len` составного индекса `(is_deleted, creation_date, id)`).
- В `src/db/article_feed.py::apply_sort_and_bounds` row-constructor `tuple_` заменён на стандартную дизъюнкцию `or_(order_expr < v, and_(order_expr == v, id_expr < id))` (и симметрично `>` для `ascending`).
- При `sort_column == "creation_date"` с фильтрами рейтинга курсор проталкивается до вычисления рейтинга, а фильтрация рейтинга не ломает индексный стриминг (подтверждено `EXPLAIN` и тестами корректности/границ в `src/db/tests/test_article_feed.py` и `src/db/tests/test_scheme.py`).
- В `src/db/tests/test_scheme.py:250` проверка ужесточена до `type == "range"` и проверки `key_len` (без `Using filesort`).
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
