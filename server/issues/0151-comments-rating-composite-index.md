---
id: 0151
title: Заменить одиночный индекс comments(author_username) на составной для user.get_rating
areas: [db, comments, users, docs, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-003]
---

# 0151. Заменить одиночный индекс `comments(author_username)` на составной для `user.get_rating`

## Цель

Сделать чтение `comments` внутри `user.get_rating` покрывающим (`Using index`) по аналогии с `articles`, исключив лишние чтения clustered index с `text VARCHAR(512)` и удалёнными комментариями перед запуском публичного профиля [0086](0086-public-user-profile-endpoint.md).

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-003`.

`src/db/scheme/comment.py:34-36`, `src/db/user.py:888-916`, `src/db/tests/test_scheme.py:258-277`. В `user.get_rating` подзапрос по `articles` использует покрывающий составной индекс (`ref=const,const`, `Extra='Using index'`), а подзапрос по `comments` опирается на одиночный `ix_comments_author_username` (`ref=const`, `Extra='Using where'`), вычитывая строки clustered index для проверки `comments.is_deleted = false` и получения `comments.article_id`.

## Инварианты

- Подзапрос рейтинга комментариев в `user.get_rating` читает `comments` через покрывающий составной индекс (`ref=const,const`, `Using index`) без обращений к clustered index.
- Ведущая колонка `author_username` составного индекса покрывает внешний ключ `comments.author_username` без дублирующего одиночного индекса.

## Первопричина

В `0074` составной индекс `(author_username, is_deleted)` добавили на `articles`, но на `comments` оставили одиночный `index=True`, а тест `test_explain_uses_composite_indexes` проверял только строку `table == "articles"`.

## Область изменений

- `src/db/scheme/comment.py` (замена `index=True` на `Index("ix_comments_author_username_is_deleted_article_id", "author_username", "is_deleted", "article_id")`).
- `src/db/tests/test_scheme.py` (проверка строки `table == "comments"` в `EXPLAIN` для `user.get_rating` и отсутствия дублирующего одиночного индекса).
- Документация: `decisions/0002-db-write-pattern-and-indexes.md` и `.agents/skills/dailytelefrog-db-schema/SKILL.md` (раздел 8 — при согласовании `ALLOW_PROTECTED_PATHS`).

## Ограничения

- Не менять формулу рейтинга и поведение с мягко удалёнными комментариями/статьями.
- Правка существующего `test_scheme.py` и `.agents/skills/dailytelefrog-db-schema/SKILL.md` требует явного согласования `ALLOW_TEST_CHANGES_PATHS` / `ALLOW_PROTECTED_PATHS`.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-003). В `src/db/scheme/comment.py` одиночный `index=True` на `author_username` заменён на составной индекс `(author_username, is_deleted, article_id)`; в `EXPLAIN` реального ORM-запроса `user.get_rating` строка `table == "comments"` использует этот индекс с `ref == "const,const"` и `Using index`.
- [ ] AC-02 (AUD-20261221-0456784-003). В `comments` нет дублирующего одиночного индекса на `author_username`, FK покрыт, а `decisions/0002-db-write-pattern-and-indexes.md` (и раздел 8 `dailytelefrog-db-schema/SKILL.md`) синхронизированы.

## Проверочные сценарии

- AC-01. На заполненной БД с активными и удалёнными комментариями перехватить реальный SQL `user.get_rating`, выполнить `EXPLAIN` и проверить строку `table == "comments"` (`key`, `ref == "const,const"`, `"Using index" in Extra`).
- AC-02. Проверить через `sqlalchemy.inspect(db_engine).get_indexes("comments")` наличие нового составного индекса и отсутствие одиночного индекса `["author_username"]`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.
