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
