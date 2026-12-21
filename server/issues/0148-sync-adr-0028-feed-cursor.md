---
id: 0148
title: Синхронизировать ADR 0028 с дизъюнктивным курсором и планом ленты
areas: [docs, db, feeds]
date: 2026-12-21
priority: P2
audit: "2026-12-21-regression-audit-v1"
findings: [AUD-20261221-574fa5f-002]
---

# 0148. Синхронизировать ADR 0028 с дизъюнктивным курсором и планом ленты

## Цель

Привести принятый ADR `0028` в соответствие с фактической реализацией курсорной пагинации и фильтрации рейтинга ленты из задачи [0128](done/0128-feed-cursor-range-scan.md).

## Проблема

[Регрессионный аудит 2026-12-21](audits/2026-12-21-regression-audit-v1.md) · P2 · `AUD-20261221-574fa5f-002`.

В принятом ADR `decisions/0028-articles-feed-filters-and-cursor-pagination.md:36` до сих пор указано, что SQL-запрос применяет кортежное keyset-условие `(order_expr, id_expr) < (v, id)` / `> (v, id)`, а в строке 28 не отражён отказ от производной таблицы `rated_articles` при `sort_column="creation_date"`. В коде `0128` (`src/db/article_feed.py:295-410`) кортежное сравнение специально заменено на явную дизъюнкцию `order_expr < v OR (order_expr == v AND id_expr < id)`, так как MySQL 8.4 на кортеже не строит range-скан по составному индексу `ix_articles_is_deleted_creation_date_id`.

## Инварианты

Принятый ADR `0028` точно описывает действующий SQL-предикат курсора и схему фильтрации рейтинга и не подталкивает к возврату регрессии `AUD-007`.

## Первопричина

При изменении SQL-механизма курсора и фильтра рейтинга в задаче `0128` напрямую затронутый ADR `0028` не был обновлён.

## Область изменений

- `decisions/0028-articles-feed-filters-and-cursor-pagination.md` (раздел «Решение», дата `updated`).
- Сверка с `src/db/article_feed.py` (`_cursor_condition`, `apply_sort_and_bounds`) и `src/db/tests/test_article_feed.py`.

## Ограничения

Изменять только документацию (`decisions/0028-articles-feed-filters-and-cursor-pagination.md`). Код, схему БД, `openapi.json` и тесты не менять.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-574fa5f-002). В `decisions/0028-articles-feed-filters-and-cursor-pagination.md` описан действующий дизъюнктивный keyset-предикат (`order_expr < v OR (order_expr = v AND id_expr < id)` и симметрично для `ascending`) с указанием причины для MySQL 8.4 (`type=range` по `ix_articles_is_deleted_creation_date_id`), а устаревшее предписание кортежного сравнения `(order_expr, id_expr) < (v, id)` удалено.
- [ ] AC-02 (AUD-20261221-574fa5f-002). Уточнено, что при `sort_column="creation_date"` границы рейтинга применяются напрямую в `WHERE` (через коррелированный скалярный подзапрос без производной таблицы `rated_articles`), дата `updated` актуализирована, и в других ADR/документах нет оставшихся ссылок на кортежный keyset-предикат.

## Проверочные сценарии

- AC-01. Сверить текст раздела «Решение» в `decisions/0028-articles-feed-filters-and-cursor-pagination.md` с `src/db/article_feed.py::_cursor_condition` и `apply_sort_and_bounds`.
- AC-02. Выполнить `grep` по `decisions/`, `docs/`, `.agents/` на `(order_expr, id_expr)` и `tuple_` и убедиться в отсутствии противоречащих описаний; выполнить `make verify`.

## Перед закрытием

Проверить ссылки и выполнить `make verify`.
