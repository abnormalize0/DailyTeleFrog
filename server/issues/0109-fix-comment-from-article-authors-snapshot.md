---
id: 0109
title: Исправить снимок авторов в comment.from_article без повторного JOIN и DISTINCT
areas: [db, comments, articles, tests]
date: 2026-12-14
---

# 0109. Исправить снимок авторов в `comment.from_article` без повторного `JOIN` и `DISTINCT`

## Задача
Устранить аномалию `READ COMMITTED` в `src/db/comment.py::from_article`, при которой активный комментарий может вернуться в `GET /articles/{id}` с ложным `author_preview: {"is_deleted": True}`, и заменить тяжёлый `SELECT DISTINCT ... JOIN comments` по `avatar VARCHAR(4096)` прямым пакетным запросом по PK `users`.

## Что известно
- В `src/db/comment.py:473-521` (`from_article`):
  - Запрос 1 (`:473-485`) читает все комментарии статьи (`comments`).
  - Запрос 2 (`:503-520`) повторно сканирует `comments` через `users JOIN comments WHERE comments.article_id = :aid AND comments.is_deleted IS false` с `SELECT DISTINCT` сразу по `(username, nickname, avatar VARCHAR(4096), description VARCHAR(256), is_deleted)` — до ~18 КБ в `utf8mb4` на ключ временной таблицы (`Using temporary`).
  - Под `READ COMMITTED` (`src/api/shared.py:193`), если между Запросом 1 и Запросом 2 автор статьи мягко удаляет единственный комментарий активного пользователя `"bob"`, `"bob"` не попадает в `authors_by_username`, и `answers()` (`src/db/comment.py:416-421`) молча подставляет `else {"is_deleted": True}` — клиент получает активный комментарий с текстом и `is_deleted: False`, но с `author_preview: {"is_deleted": True}`, ложно утверждая, что аккаунт автора удалён.
- Блокировки не требуются (`decisions/0019` §1.1): достаточно собрать уникальные `author_username` активных комментариев из уже загруженного результата Запроса 1 и выполнить прямой запрос `SELECT username, nickname, avatar, description, is_deleted FROM users WHERE users.username IN (...)` без `JOIN comments` и без `DISTINCT`.

## Готово, когда
- До правки `src/` воспроизведена Red-фаза TDD unit-тестом (через `open_snapshot` / `commit_rows` или мягкое удаление комментария между чтением комментариев и авторов), подтверждающая, что активный комментарий больше не получает ложный `author_preview: {"is_deleted": True}`.
- В `src/db/comment.py::from_article` авторы активных комментариев загружаются прямым `SELECT ... FROM users WHERE users.username IN (...)` по `author_username` из Запроса 1 без `JOIN comments` и без `DISTINCT`.
- Добавлена проверка SQL-плана/запроса (отсутствие `DISTINCT` и второго `JOIN comments` при загрузке авторов) в `src/tests/test_query_efficiency.py` или `src/db/tests/test_comment.py`.
- `make verify` и полный `make test` проходят.
