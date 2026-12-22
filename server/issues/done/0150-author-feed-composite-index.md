---
id: 0150
title: Расширить индекс articles(author_username, is_deleted) для ленты автора
areas: [db, articles, feeds, docs, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-002]
---

# 0150. Расширить индекс `articles(author_username, is_deleted)` для ленты автора

## Цель

Устранить `Using filesort` и чтение всей истории публикаций автора при курсорной выборке `GET /articles?include_authors=<author>` (ключевой сценарий перед публичным профилем [0086](../0086-public-user-profile-endpoint.md)).

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-002`.

`src/db/scheme/article.py:67-74`, `src/db/article_feed.py:225-241`. Индекс `ix_articles_author_username_is_deleted (author_username, is_deleted)` не включает `(creation_date, id)`. По E1 `EXPLAIN ANALYZE` в MySQL 8.4.13 на 600 статьях (20 авторов) запрос `GET /articles?include_authors=author_0&sort_column=creation_date&sort_direction=descending&limit=10` на **первой** и **второй (курсорной)** страницах выполняет `Extra: Using filesort` и читает все активные статьи автора, фильтруя keyset-курсор уже после индекса.

## Инварианты

- Выборка ленты одного автора с сортировкой по `creation_date` (в обоих направлениях) на первой и глубокой курсорной страницах выполняется range-сканом индекса O(limit) без `Using filesort`.
- Ведущий префикс `(author_username, is_deleted)` сохраняет покрытие FK `articles.author_username` и покрывающий план `Using index` для `user.get_rating`.

## Первопричина

Составной индекс в `0074` проектировался только под `user.get_rating`, без учёта сортировки `(creation_date, id)` и cursor-пагинации при фильтрации по автору.

## Область изменений

- `src/db/scheme/article.py` (расширение индекса до `(author_username, is_deleted, creation_date, id)`).
- `src/db/tests/test_scheme.py`, `src/db/tests/test_article_feed.py` (`EXPLAIN` / `EXPLAIN ANALYZE` для `include_authors` на первой и глубокой страницах в обоих направлениях).
- Документация: `decisions/0002-db-write-pattern-and-indexes.md` и `.agents/skills/dailytelefrog-db-schema/SKILL.md` (раздел 8 — при согласовании `ALLOW_PROTECTED_PATHS`).

## Ограничения

- Не добавлять дублирующий одиночный индекс на `articles.author_username` и не менять контракт `GET /articles`.
- Правка `test_scheme.py` / `.agents/skills/dailytelefrog-db-schema/SKILL.md` требует явного согласования `ALLOW_TEST_CHANGES_PATHS` / `ALLOW_PROTECTED_PATHS`.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-002). В `src/db/scheme/article.py` составной индекс по автору покрывает `(author_username, is_deleted, creation_date, id)`; `EXPLAIN` и `EXPLAIN ANALYZE` для `article.feed_get` с `include_authors=[single_author]` (оба направления сортировки `descending`/`ascending`, первая и глубокая курсорная страницы) показывают range/ref-скан без `Using filesort` и `actual rows <= limit + 1`.
- [x] AC-02 (AUD-20261221-0456784-002). `user.get_rating` сохраняет `Using index` по `articles`, одиночный индекс на `articles.author_username` отсутствует, а описание индекса в `decisions/0002-db-write-pattern-and-indexes.md` (и `dailytelefrog-db-schema/SKILL.md`) синхронизировано.

## Проверочные сценарии

- AC-01. На заполненной выборке (минимум 200+ статей и 60+ статей одного автора) выполнить `EXPLAIN` и `EXPLAIN ANALYZE` для 1-й и глубокой курсорной страницы `include_authors=["author_0"]` в обоих направлениях (`descending` и `ascending`), проверить отсутствие `Using filesort`, `key_len` и `actual rows <= limit + 1`.
- AC-02. Проверить план `user.get_rating` и отсутствие дублирующего одиночного индекса в `src/db/tests/test_scheme.py`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0150-author-feed-composite-index`.
- **Что сделано**:
  - В `src/db/scheme/article.py` расширен составной индекс `ix_articles_author_username_is_deleted` до `ix_articles_author_username_is_deleted_creation_date_id (author_username, is_deleted, creation_date, id)` (55 символов ≤ 64 в MySQL), обновлены комментарии в `src/db/scheme/article.py` и `src/db/user.py`.
  - В `src/db/tests/test_article_feed.py` добавлены unit-тесты `test_author_feed_uses_composite_index_without_filesort` (`EXPLAIN` и `EXPLAIN ANALYZE` на 300 статьях / 90 статьях `author_0` для 1-й и глубокой курсорной страниц в обоих направлениях сортировки `descending`/`ascending`) и `test_author_feed_boundary_deleted_and_missing_authors` (удалённый/несуществующий автор и курсор за пределами публикаций).
  - В `src/db/tests/test_scheme.py` (по согласованию `ALLOW_TEST_CHANGES_PATHS`) обновлены проверки состава индекса и добавлена явная проверка `"Using index"` для `articles` в `user.get_rating`.
  - Синхронизирована документация: `decisions/0002-db-write-pattern-and-indexes.md` и `.agents/skills/dailytelefrog-db-schema/SKILL.md` (по согласованию `ALLOW_PROTECTED_PATHS`).
- **Причины и решения** — прежний индекс `(author_username, is_deleted)` не содержал `(creation_date, id)`, поэтому MySQL 8.4 выполнял `Using filesort` и читал все активные статьи автора на каждой странице `GET /articles?include_authors=<author>`. Расширение индекса с сохранением ведущего префикса `(author_username, is_deleted)` устранило `Using filesort` и обеспечило range-скан `key_len = 143` (130 + 1 + 8 + 4) и `actual rows <= limit + 1` на глубоких страницах в обоих направлениях без изменений SQL-логики `article_feed.py`, одновременно сохранив покрытие FK и `Using index` в `user.get_rating`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/db/tests/test_article_feed.py::test_author_feed_uses_composite_index_without_filesort` (1-я страница: `ref`/`range`, `key_len >= 131`, без `Using filesort`/`Sort:`, `actual rows <= 11`; глубокая курсорная страница после 50-й статьи в `descending` и `ascending`: `range`, `key_len == 143`, без `Using filesort`/`Sort:`, `actual rows <= 11`) + `test_author_feed_boundary_deleted_and_missing_authors` — PASS в `make test` (779 unit + 155 e2e) | PASS |
| AC-02 | `src/db/tests/test_scheme.py::test_composite_indexes_exist_in_mysql` (наличие 4-колоночного индекса, отсутствие одиночных `("author_username",)` и `("creation_date",)`) и `test_explain_uses_composite_indexes` (`user.get_rating`: `type == "ref"`, `ref == "const,const"`, `"Using index"` в `Extra`), `grep` по старому имени индекса (0 активных ссылок), обновлённые `decisions/0002-db-write-pattern-and-indexes.md` и `.agents/skills/dailytelefrog-db-schema/SKILL.md`, `make verify` (GUARD PASSED, 77 passed, QUALITY GATE PASSED) | PASS |

**Проверенные аналогичные места**:
- Цепочка `GET /articles` (`src/api/routes/articles.py` → `src/backend.py::feed_get` → `src/db/article.py::feed_get` → `src/db/article_feed.py`): `include={"authors": ...}`, дизъюнктивный keyset-предикат и `limit + 1` сохранены без изменения контракта.
- Общая лента `ix_articles_is_deleted_creation_date_id` — уже включает `(creation_date, id)` и покрыта `test_feed_cursor_uses_index_range_scan_without_prefix_drift`.
- Одиночный индекс `comments(author_username)` в `user.get_rating` — вынесен в отдельную задачу `0151` (за пределами данной задачи).
