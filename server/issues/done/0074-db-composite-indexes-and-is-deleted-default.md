---
id: 0074
title: Добавить составные индексы БД и server_default для is_deleted
areas: [db, tests]
date: 2026-12-02
---

# 0074. Добавить составные индексы БД и `server_default` для `is_deleted`

## Проблема
1. **Отсутствующие составные индексы (`src/db/scheme/article.py:29,44-50`, `src/db/scheme/comment.py:27-36,44,66`):**
   - `comments`: `from_article` выполняет `WHERE article_id = ? ORDER BY creation_date ASC, id ASC`; при одиночном `IX(article_id)` MySQL вынужден делать `Using filesort`. Нужен составной индекс `(article_id, creation_date, id)`.
   - `articles`: лента по умолчанию фильтрует `WHERE is_deleted = FALSE ORDER BY creation_date DESC, id DESC`, а `user.get_rating` — `WHERE author_username = ? AND is_deleted = FALSE`. Отсутствуют составные индексы `(is_deleted, creation_date, id)` и `(author_username, is_deleted)`.
2. **Отсутствует `server_default` на `is_deleted` (`src/db/scheme/{user,article,comment}.py`):** задан только Python-side `default=False` без `server_default=false()`, из-за чего прямая вставка в MySQL в строгом `sql_mode` без явного `is_deleted` падает.

## Что нужно сделать
1. Добавить составные индексы `(article_id, creation_date, id)` в `Comment`, а также `(is_deleted, creation_date, id)` и `(author_username, is_deleted)` в `Article`.
2. Добавить `server_default=false()` к колонкам `is_deleted` в `User`, `Article`, `Comment`.
3. Покрыть тестами схему/планы и обновить `decisions/0002-db-write-pattern-and-indexes.md`.

## Готово, когда
- Все три составных индекса и `server_default=false()` присутствуют в моделях `src/db/scheme/` и создаются в MySQL.
- `make verify` и полный `make test` проходят без ошибок.

## Итог

- **Ветка:** `issue-0074-db-composite-indexes-and-is-deleted-default`
- **Что сделано:**
  - В `src/db/scheme/comment.py` добавлен составной индекс `ix_comments_article_id_creation_date_id` `(article_id, creation_date, id)` взамен одиночного `index=True` на `article_id`, а для `is_deleted` задан `server_default=false()`.
  - В `src/db/scheme/article.py` добавлены составные индексы `ix_articles_is_deleted_creation_date_id` `(is_deleted, creation_date, id)` и `ix_articles_author_username_is_deleted` `(author_username, is_deleted)` взамен одиночных `index=True` на `creation_date` и `author_username`, а для `is_deleted` задан `server_default=false()`.
  - В `src/db/scheme/user.py` для `is_deleted` задан `server_default=false()`.
  - В `src/db/article.py` (`pages_get`) и `src/db/user.py` (`get_rating`) фильтрация `Article.is_deleted.is_(False)` заменена на `Article.is_deleted == false()`.
  - Добавлен набор unit-тестов `src/db/tests/test_scheme.py` (проверка индексов в MySQL, `EXPLAIN` перехваченных реальных ORM-запросов, прямая SQL-вставка без `is_deleted` и негативная проверка `NULL`).
  - Обновлён чек-лист в `decisions/0002-db-write-pattern-and-indexes.md` и добавлена запись в `issues/REJECT_LOG.md`.
- **Причины и решения:**
  - Одиночные индексы на `Comment.article_id`, `Article.author_username` и `Article.creation_date` удалены, чтобы не поддерживать дублирующие B-деревья: `article_id` и `author_username` стали лидирующими колонками составных индексов (покрывают FK и выборки), а все запросы ленты всегда фильтруют `is_deleted = FALSE`.
  - По замечанию независимого ревьюера обнаружено, что `.is_(False)` компилируется SQLAlchemy в `IS false`, из-за чего MySQL 8 не фиксирует `is_deleted` в составном индексе и уходит в `type=index` + `Using filesort`; замена на `== false()` даёт `type=ref` без `filesort` (`Backward index scan; Using index` для ленты и `ref=const,const` для `user.get_rating`).
  - При переходе на существующую БД без миграций таблицы нужно пересоздать, чтобы новые индексы и `DEFAULT false` появились в MySQL.
