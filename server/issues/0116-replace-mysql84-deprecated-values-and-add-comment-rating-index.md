---
id: 0116
title: Убрать deprecated VALUES() в UPSERT MySQL 8.4 и добавить составной индекс comments для user.get_rating
areas: [db, articles, comments, users, tests]
date: 2026-12-14
---

# 0116. Убрать deprecated `VALUES()` в UPSERT MySQL 8.4 и добавить составной индекс `comments` для `user.get_rating`

## Задача
Убрать генерацию устаревшей в MySQL 8.4 функции `VALUES(col)` (warning `1287`) из всех 4 `ON DUPLICATE KEY UPDATE`-запросов и выровнять индексирование `comments` с `articles` для покрывающего скана в `user.get_rating`.

## Что известно
- **Deprecated `VALUES(col)` в MySQL 8.4 (`mysql:8.4.13`):**
  - Во всех 4 UPSERT-функциях (`src/db/article.py:570`, `src/db/comment.py:252`, `src/db/user.py:603`, `src/db/user.py:671`) используется `stmt.on_duplicate_key_update(reaction_type=stmt.inserted.reaction_type)` / `relation_type=stmt.inserted.relation_type`.
  - SQLAlchemy 2.1.9 компилирует это в `ON DUPLICATE KEY UPDATE ... = VALUES(...)`, что в MySQL 8.4 выдаёт warning `1287 ('VALUES function' is deprecated and will be removed in a future release)` на каждый вызов.
  - Поскольку вставляется 1 строка с константным enum-значением, прямая передача `reaction_type=reaction_type.value` / `relation_type=relation_type.value` компилируется в `ON DUPLICATE KEY UPDATE ... = %s` без `VALUES()`.
- **Асимметрия индекса `comments` в `user.get_rating`:**
  - В `src/db/user.py:916-927` (`get_rating`) подзапрос по комментариям фильтрует `Comment.author_username == username, Comment.is_deleted == false()` и джойнит `Article` по `Comment.article_id`.
  - В отличие от `articles` (где создан составной `ix_articles_author_username_is_deleted`, проверяемый в `src/db/tests/test_scheme.py:254-277`), у `Comment.author_username` (`src/db/scheme/comment.py:37-39`) оставлен одиночный `index=True`, из-за чего InnoDB обращается к кластерному PK (с `text VARCHAR(512)`) на каждый комментарий автора.
  - Замена `index=True` на составной покрывающий `Index("ix_comments_author_username_is_deleted_article_id", "author_username", "is_deleted", "article_id")` не добавляет лишний индекс, сохраняет покрытие FK на `users.username` и переводит скан `comments` в `user.get_rating` на `Using index` (`ref='const,const'`).
- Правка существующего `src/db/tests/test_scheme.py` потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- Во всех 4 UPSERT (`src/db/article.py`, `src/db/comment.py`, `src/db/user.py`) `stmt.inserted.*` заменён на прямое значение `.value`; проверено unit-тестом, что сгенерированный SQL не содержит `VALUES(` и MySQL 8.4 не выдаёт warning `1287`.
- В `src/db/scheme/comment.py` одиночный `index=True` на `author_username` заменён на составной индекс `(author_username, is_deleted, article_id)`, в `src/db/tests/test_scheme.py` проверен `EXPLAIN` подзапроса комментариев в `user.get_rating` (и отсутствие дублирующего одиночного индекса `("author_username",)`).
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
