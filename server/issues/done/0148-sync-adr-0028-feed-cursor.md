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

Привести принятый ADR `0028` в соответствие с фактической реализацией курсорной пагинации и фильтрации рейтинга ленты из задачи [0128](0128-feed-cursor-range-scan.md).

## Проблема

[Регрессионный аудит 2026-12-21](../audits/2026-12-21-regression-audit-v1.md) · P2 · `AUD-20261221-574fa5f-002`.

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

- [x] AC-01 (AUD-20261221-574fa5f-002). В `decisions/0028-articles-feed-filters-and-cursor-pagination.md` описан действующий дизъюнктивный keyset-предикат (`order_expr < v OR (order_expr = v AND id_expr < id)` и симметрично для `ascending`) с указанием причины для MySQL 8.4 (`type=range` по `ix_articles_is_deleted_creation_date_id`), а устаревшее предписание кортежного сравнения `(order_expr, id_expr) < (v, id)` удалено.
- [x] AC-02 (AUD-20261221-574fa5f-002). Уточнено, что при `sort_column="creation_date"` границы рейтинга применяются напрямую в `WHERE` (через коррелированный скалярный подзапрос без производной таблицы `rated_articles`), дата `updated` актуализирована, и в других ADR/документах нет оставшихся ссылок на кортежный keyset-предикат.

## Проверочные сценарии

- AC-01. Сверить текст раздела «Решение» в `decisions/0028-articles-feed-filters-and-cursor-pagination.md` с `src/db/article_feed.py::_cursor_condition` и `apply_sort_and_bounds`.
- AC-02. Выполнить `grep` по `decisions/`, `docs/`, `.agents/` на `(order_expr, id_expr)` и `tuple_` и убедиться в отсутствии противоречащих описаний; выполнить `make verify`.

## Перед закрытием

Проверить ссылки и выполнить `make verify`.

## Итог

- **Ветка** — `issue-0148-sync-adr-0028-feed-cursor`.
- **Что сделано** — обновлён `decisions/0028-articles-feed-filters-and-cursor-pagination.md`: дата `updated` изменена на `2026-12-21`; в разделах «Правило для агента» и «Решение» заменено устаревшее предписание кортежного keyset-сравнения на явную дизъюнкцию `order_expr < v OR (order_expr = v AND id_expr < id)` (и симметрично для `ascending`) с обоснованием для MySQL 8.4 (`type=range`, `key_len=13` по `ix_articles_is_deleted_creation_date_id` вместо `type=ref`, `key_len=1`); уточнено, что при `sort_column="creation_date"` границы рейтинга применяются напрямую в `WHERE` через коррелированный скалярный подзапрос `rating_expression()` (`BETWEEN` при обеих границах либо `>=`/`<=`) без производной таблицы `rated_articles`, тогда как `rated_articles` используется только при `sort_column="rating"`.
- **Причины и решения** — в задаче `0128` механизм курсора и фильтра рейтинга был переведён на дизъюнкцию и прямое условие `WHERE` ради устранения линейного сканирования префикса и материализации (`AUD-007`), но ADR `0028` остался в старой редакции. Правка синхронизирует принятый ADR с фактическим кодом `src/db/article_feed.py` (`_cursor_condition`, `apply_sort_and_bounds`) без изменения кода, схемы БД и контрактов.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | Сверка `decisions/0028-articles-feed-filters-and-cursor-pagination.md` с `src/db/article_feed.py::_cursor_condition` и `apply_sort_and_bounds`: описан дизъюнктивный keyset-предикат для `descending`/`ascending` и причина для MySQL 8.4 (`type=range`, `key_len=13` по `ix_articles_is_deleted_creation_date_id`), кортежное сравнение удалено | PASS |
| AC-02 | Уточнён прямой фильтр рейтинга в `WHERE` без `rated_articles` при `sort_column="creation_date"`, `updated: 2026-12-21`; `grep -rn -E '\(order_expr,\s*id_expr\)|tuple_' decisions/ docs/ .agents/` вернул `0` совпадений; `make verify` — `GUARD PASSED`, `77 passed`, `QUALITY GATE PASSED` | PASS |

**Проверенные аналогичные места** — `decisions/` (`0002`, `0004`, `0028` и все остальные ADR), `docs/`, `.agents/` (включая `.agents/skills/dailytelefrog-db-schema/SKILL.md`), `src/`, `tests/`, `Makefile`: иных противоречащих описаний keyset-предиката или `rated_articles` не обнаружено.
