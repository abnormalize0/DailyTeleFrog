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

Устранить `Using filesort` и чтение всей истории публикаций автора при курсорной выборке `GET /articles?include_authors=<author>` (ключевой сценарий перед публичным профилем [0086](0086-public-user-profile-endpoint.md)).

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-002`.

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

- [ ] AC-01 (AUD-20261221-0456784-002). В `src/db/scheme/article.py` составной индекс по автору покрывает `(author_username, is_deleted, creation_date, id)`; `EXPLAIN` и `EXPLAIN ANALYZE` для `article.feed_get` с `include_authors=[single_author]` (оба направления сортировки `descending`/`ascending`, первая и глубокая курсорная страницы) показывают range/ref-скан без `Using filesort` и `actual rows <= limit + 1`.
- [ ] AC-02 (AUD-20261221-0456784-002). `user.get_rating` сохраняет `Using index` по `articles`, одиночный индекс на `articles.author_username` отсутствует, а описание индекса в `decisions/0002-db-write-pattern-and-indexes.md` (и `dailytelefrog-db-schema/SKILL.md`) синхронизировано.

## Проверочные сценарии

- AC-01. На заполненной выборке (минимум 200+ статей и 60+ статей одного автора) выполнить `EXPLAIN` и `EXPLAIN ANALYZE` для 1-й и глубокой курсорной страницы `include_authors=["author_0"]` в обоих направлениях (`descending` и `ascending`), проверить отсутствие `Using filesort`, `key_len` и `actual rows <= limit + 1`.
- AC-02. Проверить план `user.get_rating` и отсутствие дублирующего одиночного индекса в `src/db/tests/test_scheme.py`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.
