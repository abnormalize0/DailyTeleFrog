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

Сделать чтение `comments` внутри `user.get_rating` покрывающим (`Using index`) по аналогии с `articles`, исключив лишние чтения clustered index с `text VARCHAR(512)` и удалёнными комментариями перед запуском публичного профиля [0086](../0086-public-user-profile-endpoint.md).

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-003`.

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

- [x] AC-01 (AUD-20261221-0456784-003). В `src/db/scheme/comment.py` одиночный `index=True` на `author_username` заменён на составной индекс `(author_username, is_deleted, article_id)`; в `EXPLAIN` реального ORM-запроса `user.get_rating` строка `table == "comments"` использует этот индекс с `ref == "const,const"` и `Using index`.
- [x] AC-02 (AUD-20261221-0456784-003). В `comments` нет дублирующего одиночного индекса на `author_username`, FK покрыт, а `decisions/0002-db-write-pattern-and-indexes.md` (и раздел 8 `dailytelefrog-db-schema/SKILL.md`) синхронизированы.

## Проверочные сценарии

- AC-01. На заполненной БД с активными и удалёнными комментариями перехватить реальный SQL `user.get_rating`, выполнить `EXPLAIN` и проверить строку `table == "comments"` (`key`, `ref == "const,const"`, `"Using index" in Extra`).
- AC-02. Проверить через `sqlalchemy.inspect(db_engine).get_indexes("comments")` наличие нового составного индекса и отсутствие одиночного индекса `["author_username"]`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0151-comments-rating-composite-index`.
- **Что сделано**:
  - В `src/db/scheme/comment.py` удалён одиночный `index=True` на `Comment.author_username` и добавлен составной индекс `ix_comments_author_username_is_deleted_article_id (author_username, is_deleted, article_id)` (49 символов ≤ 64 в MySQL), обновлены комментарии в `src/db/scheme/comment.py` и `src/db/user.py`.
  - В `src/db/tests/test_scheme.py` (по согласованию `ALLOW_TEST_CHANGES_PATHS`) добавлены проверки состава нового индекса, отсутствия дублирующего одиночного `("author_username",)` и наличия FK `comments.author_username -> users.username` (`test_composite_indexes_exist_in_mysql`), проверка плана `EXPLAIN` для строки `table == "comments"` (`key`, `type == "ref"`, `ref == "const,const"`, `"Using index"`) в `user.get_rating` с активными/удалёнными комментариями и `CommentReaction` (`test_explain_uses_composite_indexes`), а также негативно-граничный тест `test_comments_author_fk_and_deleted_rating_boundary` (`RESTRICT` FK + исключение удалённых комментариев и комментариев удалённых статей).
  - Синхронизированы `decisions/0002-db-write-pattern-and-indexes.md` и раздел 8 `.agents/skills/dailytelefrog-db-schema/SKILL.md` (по согласованию `ALLOW_PROTECTED_PATHS`).
- **Причины и решения** — в `0074` составной индекс с `is_deleted` был добавлен только на `articles`, а `comments.author_username` оставался одиночным, из-за чего MySQL в `user.get_rating` читал clustered index (`text VARCHAR(2048)` и удалённые строки) для фильтрации `is_deleted = FALSE` и извлечения `article_id`. Составной индекс `(author_username, is_deleted, article_id)` с автоматически дописываемым InnoDB PK `id` делает чтение `comments` полностью покрывающим (`Using index`, `ref=const,const`) без изменения формулы рейтинга и одновременно покрывает внешний ключ на `users.username`. Так как миграций пока нет, на существующих локальных БД таблицы нужно пересоздать.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/db/tests/test_scheme.py::test_explain_uses_composite_indexes` (перехват реального SQL `user.get_rating` на 30 комментариях с активными/удалёнными строками и 60 `CommentReaction`: `table == "comments"`, `key == "ix_comments_author_username_is_deleted_article_id"`, `type == "ref"`, `ref == "const,const"`, `"Using index" in Extra`) + `test_comments_author_fk_and_deleted_rating_boundary` — PASS в полном `make test` (780 unit + 155 e2e) | PASS |
| AC-02 | `src/db/tests/test_scheme.py::test_composite_indexes_exist_in_mysql` (наличие 3-колоночного индекса, отсутствие `("author_username",)`, наличие FK `comments.author_username -> users.username`) + `test_comments_author_fk_and_deleted_rating_boundary` (проверка `RESTRICT` в MySQL), `grep` по `ix_comments_author_username` (0 устаревших ссылок), обновлённые `decisions/0002-db-write-pattern-and-indexes.md` и `.agents/skills/dailytelefrog-db-schema/SKILL.md`, `make verify` (`GUARD PASSED`, 77 passed, `QUALITY GATE PASSED`) | PASS |

**Проверенные аналогичные места**:
- `src/db/scheme/article.py` и `src/db/scheme/comment.py` — `articles.author_username` (`ix_articles_author_username_is_deleted_creation_date_id`) и `comments.article_id` (`ix_comments_article_id_creation_date_id`) уже покрыты составными индексами без одиночных дублей; `comments.parent_id` остаётся с `index=True`, так как не является ведущей колонкой составного индекса.
- `src/db/user.py::get_rating` — оба подзапроса (`article_rating` и `comment_rating`) используют `== false()`, обеспечивая `ref=const,const` в MySQL 8.
- `src/db/comment.py` (`author_username` на строках 203, 453, 612) — других выборок с фильтрацией `WHERE comments.author_username = ...` нет (фильтрация идёт по PK `comments.id` или `comments.article_id`).
